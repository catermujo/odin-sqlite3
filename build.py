#!/usr/bin/env python3
"""Build SQLite native libraries for odin-sqlite3."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_SQLITE_REPOSITORY = "https://github.com/sqlite/sqlite.git"
DEFAULT_SQLITE_REVISION = "version-3.45.1"
DEFAULT_SQLITE_COMMIT = "189e44dfecdc7868bb860dfb5d98eab371318c37"

DARWIN_INSTALL_NAME = "@rpath/libsqlite3.dylib"
DEFAULT_ANDROID_SDK_FALLBACK = Path("/Volumes/gamedev/android/sdk")


def run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    if dry_run:
        prefix = f"(cwd={cwd}) " if cwd is not None else ""
        print(f"[dry-run] {prefix}{' '.join(cmd)}")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            check=True,
            text=True,
            capture_output=capture,
        )
    except FileNotFoundError as exc:
        raise SystemExit(f"Required executable not found: {cmd[0]}") from exc
    except subprocess.CalledProcessError as exc:
        details = ""
        if capture:
            stderr = (exc.stderr or "").strip()
            stdout = (exc.stdout or "").strip()
            details = f"\n{stderr or stdout}" if (stderr or stdout) else ""
        raise SystemExit(f"Command failed ({exc.returncode}): {' '.join(cmd)}{details}") from exc


def require_command(name: str) -> str:
    resolved = shutil.which(name)
    if not resolved:
        raise SystemExit(f"Missing required command: {name}")
    return resolved


def detect_os() -> str:
    system = platform.system().lower()
    if system == "darwin":
        return "darwin"
    if system == "linux":
        return "linux"
    if system == "windows":
        return "windows"
    raise SystemExit(f"Unsupported host OS: {platform.system()}")


def normalize_arch(raw_arch: str, host_os: str, target: str) -> str:
    arch = raw_arch.strip().lower()
    if arch in {"x86_64", "amd64", "x64"}:
        return "x64"
    if arch in {"aarch64", "arm64", "arm64-v8a"}:
        return "arm64"
    if target == "host" and host_os == "windows" and arch == "x86":
        return "x64"
    raise SystemExit(f"Unsupported architecture: {raw_arch}")


def resolve_arch(host_os: str, target: str, arch_override: str | None) -> str:
    if target == "host":
        if arch_override:
            return normalize_arch(arch_override, host_os, target)
        if host_os == "windows":
            raw = os.environ.get("VSCMD_ARG_TGT_ARCH") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
        else:
            raw = platform.machine()
        return normalize_arch(raw, host_os, target)

    arch = normalize_arch(arch_override, host_os, target) if arch_override else "arm64"
    if target == "ios" and arch != "arm64":
        raise SystemExit(f"Unsupported iOS architecture: {arch} (only arm64 is supported)")
    if target in {"android", "iossim"} and arch not in {"arm64", "x64"}:
        raise SystemExit(f"Unsupported {target} architecture: {arch}")
    return arch


def resolve_mode(target: str, mode_override: str | None) -> str:
    if target in {"ios", "iossim"}:
        if mode_override is None:
            return "static"
        if mode_override != "static":
            raise SystemExit(f"Target {target} supports static builds only (got --mode {mode_override})")
        return "static"
    return mode_override or "all"


def parse_version_key(name: str) -> tuple[int | str, ...]:
    parts: list[int | str] = []
    for token in name.replace("-", ".").split("."):
        parts.append(int(token) if token.isdigit() else token)
    return tuple(parts)


def resolve_android_ndk() -> Path:
    for env_name in ("ODIN_ANDROID_NDK", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
        value = os.environ.get(env_name)
        if value:
            ndk_dir = Path(value)
            if ndk_dir.is_dir():
                return ndk_dir
            raise SystemExit(f"{env_name} points to a missing directory: {ndk_dir}")

    sdk_dir: Path | None = None
    for env_name in ("ODIN_ANDROID_SDK", "ANDROID_SDK_ROOT", "ANDROID_HOME"):
        value = os.environ.get(env_name)
        if value:
            candidate = Path(value)
            if candidate.is_dir():
                sdk_dir = candidate
                break
    if sdk_dir is None and DEFAULT_ANDROID_SDK_FALLBACK.is_dir():
        sdk_dir = DEFAULT_ANDROID_SDK_FALLBACK

    if sdk_dir is not None:
        ndk_root = sdk_dir / "ndk"
        if ndk_root.is_dir():
            candidates = [p for p in ndk_root.iterdir() if p.is_dir()]
            if candidates:
                candidates.sort(key=lambda p: parse_version_key(p.name), reverse=True)
                return candidates[0]

    raise SystemExit(
        "Android NDK not found. Set ODIN_ANDROID_NDK/ANDROID_NDK_HOME/ANDROID_NDK_ROOT "
        "or ODIN_ANDROID_SDK/ANDROID_SDK_ROOT/ANDROID_HOME."
    )


def resolve_ndk_llvm_bin(ndk_dir: Path) -> Path:
    candidates = sorted(p for p in (ndk_dir / "toolchains" / "llvm" / "prebuilt").glob("*/bin") if p.is_dir())
    if not candidates:
        raise SystemExit(f"Android NDK LLVM prebuilt bin directory not found under {ndk_dir}")
    return candidates[0]


def git_stdout(repo_dir: Path, *args: str) -> str:
    result = run_cmd(["git", "-C", str(repo_dir), *args], capture=True)
    return result.stdout.strip()


def ensure_upstream_source(
    source_dir: Path,
    repository: str,
    revision: str,
    expected_commit: str,
    dry_run: bool = False,
) -> None:
    if source_dir.exists():
        if not (source_dir / ".git").exists():
            raise SystemExit(f"SQLite source path exists but is not a git checkout: {source_dir}")
        status = git_stdout(source_dir, "status", "--porcelain", "--untracked-files=no")
        if status:
            raise SystemExit(
                f"SQLite source checkout has uncommitted changes: {source_dir}\n"
                "Clean or remove it before rebuilding."
            )
    else:
        require_command("git")
        print(f"Cloning {repository} ({revision}) into {source_dir}...")
        if dry_run:
            run_cmd(
                ["git", "clone", "--depth=1", "--branch", revision, repository, str(source_dir)],
                dry_run=True,
            )
            return
        clone_proc = subprocess.run(
            ["git", "clone", "--depth=1", "--branch", revision, repository, str(source_dir)],
            check=False,
            text=True,
        )
        if clone_proc.returncode != 0:
            if source_dir.exists():
                shutil.rmtree(source_dir)
            run_cmd(["git", "clone", "--depth=1", repository, str(source_dir)])
            run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision])
            run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"])

    head = git_stdout(source_dir, "rev-parse", "HEAD")
    if head.lower() != expected_commit.lower():
        raise SystemExit(
            f"SQLite source checkout does not match pinned commit: {expected_commit} (found {head})"
        )


def resolve_msvc_tools(modes: tuple[str, ...]) -> tuple[str, str | None, str | None]:
    require_command("nmake")
    cl_path = shutil.which("cl.exe") or shutil.which("cl")
    if not cl_path:
        raise SystemExit("Missing required command: cl")
    msvc_bin = Path(cl_path).resolve().parent
    link_path: str | None = None
    lib_path: str | None = None
    if "shared" in modes:
        candidate = msvc_bin / "link.exe"
        if not candidate.is_file():
            raise SystemExit(f"Missing MSVC linker: {candidate}")
        link_path = str(candidate)
    if "static" in modes:
        candidate = msvc_bin / "lib.exe"
        if not candidate.is_file():
            raise SystemExit(f"Missing MSVC librarian: {candidate}")
        lib_path = str(candidate)
    return cl_path, link_path, lib_path


def generate_amalgamation(
    source_dir: Path,
    host_os: str,
    cc: str,
    make_cmd: str,
    dry_run: bool = False,
) -> Path:
    amalgamation = source_dir / "sqlite3.c"
    if amalgamation.is_file() and not dry_run:
        return amalgamation

    if host_os == "windows":
        print("Generating sqlite3.c amalgamation via make.bat...")
        run_cmd(["cmd", "/c", "make.bat", "sqlite3.c"], cwd=source_dir, dry_run=dry_run)
    else:
        env = os.environ.copy()
        env["CC"] = cc
        print("Configuring SQLite source tree...")
        run_cmd(["./configure", "--disable-tcl"], cwd=source_dir, env=env, dry_run=dry_run)
        print("Generating sqlite3.c amalgamation...")
        run_cmd([make_cmd, "sqlite3.c"], cwd=source_dir, env=env, dry_run=dry_run)

    if not dry_run and not amalgamation.is_file():
        raise SystemExit(f"Expected amalgamation missing after generation: {amalgamation}")
    return amalgamation


def ensure_darwin_install_name(dylib_path: Path, dry_run: bool = False) -> None:
    if dry_run:
        print(f"[dry-run] Verify install name {DARWIN_INSTALL_NAME} on {dylib_path}")
        return
    result = run_cmd(["otool", "-D", str(dylib_path)], capture=True)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    current_id = lines[1] if len(lines) >= 2 else ""
    if current_id != DARWIN_INSTALL_NAME:
        print(f"Setting install name on {dylib_path.name} ({current_id or '<empty>'} -> {DARWIN_INSTALL_NAME})...")
        run_cmd(["install_name_tool", "-id", DARWIN_INSTALL_NAME, str(dylib_path)])


def expected_artifacts(output_dir: Path, platform_tag: str, mode: str) -> list[Path]:
    modes = ("shared", "static") if mode == "all" else (mode,)
    files: list[Path] = []
    for item in modes:
        if platform_tag == "darwin":
            if item == "shared":
                files.append(output_dir / "libsqlite3.dylib")
            else:
                files.append(output_dir / "sqlite3.darwin.a")
        elif platform_tag in {"linux", "android"}:
            if item == "shared":
                files.append(output_dir / "libsqlite3.so")
            else:
                files.append(output_dir / f"sqlite3.{platform_tag}.a")
        elif platform_tag in {"ios", "iossim"}:
            files.append(output_dir / f"sqlite3.{platform_tag}.a")
        elif platform_tag == "windows":
            if item == "shared":
                files.extend([output_dir / "sqlite3.dll", output_dir / "sqlite3_shared.lib"])
            else:
                files.append(output_dir / "sqlite3.lib")
    return files


def build_shared_unix(
    amalgamation: Path,
    output_dir: Path,
    host_os: str,
    cc: str,
    dry_run: bool = False,
) -> None:
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
    if host_os == "darwin":
        out = output_dir / "libsqlite3.dylib"
        print(f"Building {out.name}...")
        run_cmd(
            [
                cc,
                "-O2",
                "-DNDEBUG",
                "-DSQLITE_ENABLE_RTREE",
                "-DSQLITE_ENABLE_FTS5",
                "-dynamiclib",
                str(amalgamation),
                f"-Wl,-install_name,{DARWIN_INSTALL_NAME}",
                "-o",
                str(out),
            ],
            dry_run=dry_run,
        )
        ensure_darwin_install_name(out, dry_run=dry_run)
    elif host_os == "linux":
        out = output_dir / "libsqlite3.so"
        print(f"Building {out.name}...")
        run_cmd(
            [
                cc,
                "-O2",
                "-DNDEBUG",
                "-DSQLITE_ENABLE_RTREE",
                "-DSQLITE_ENABLE_FTS5",
                "-fPIC",
                "-shared",
                str(amalgamation),
                "-Wl,-soname,libsqlite3.so",
                "-ldl",
                "-lpthread",
                "-lm",
                "-o",
                str(out),
            ],
            dry_run=dry_run,
        )
    else:
        raise SystemExit(f"Unsupported Unix host OS: {host_os}")


def build_static_unix(
    amalgamation: Path,
    output_dir: Path,
    host_os: str,
    cc: str,
    ar: str,
    dry_run: bool = False,
) -> None:
    lib_name = "sqlite3.darwin.a" if host_os == "darwin" else "sqlite3.linux.a"
    out = output_dir / lib_name
    print(f"Building {out.name}...")
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sqlite-static-") as tmp_dir:
        obj_path = Path(tmp_dir) / "sqlite3.o"
        run_cmd(
            [
                cc,
                "-O2",
                "-DNDEBUG",
                "-DSQLITE_ENABLE_RTREE",
                "-DSQLITE_ENABLE_FTS5",
                "-fPIC",
                "-c",
                str(amalgamation),
                "-o",
                str(obj_path),
            ],
            dry_run=dry_run,
        )
        if not dry_run and out.exists():
            out.unlink()
        run_cmd([ar, "rcs", str(out), str(obj_path)], dry_run=dry_run)


def build_android(
    amalgamation: Path,
    output_dir: Path,
    arch: str,
    mode: str,
    android_api: str,
    dry_run: bool = False,
) -> None:
    ndk_dir = resolve_android_ndk()
    llvm_bin = resolve_ndk_llvm_bin(ndk_dir)
    triple = "aarch64-linux-android" if arch == "arm64" else "x86_64-linux-android"
    clang_name = f"{triple}{android_api}-clang" + (".cmd" if os.name == "nt" else "")
    clang_path = llvm_bin / clang_name
    llvm_ar = llvm_bin / ("llvm-ar.exe" if os.name == "nt" else "llvm-ar")

    if not dry_run:
        if not clang_path.is_file():
            raise SystemExit(f"Android NDK clang compiler not found: {clang_path}")
        if mode == "static" and not llvm_ar.is_file():
            raise SystemExit(f"Android NDK llvm-ar not found: {llvm_ar}")
        output_dir.mkdir(parents=True, exist_ok=True)

    if mode == "shared":
        out = output_dir / "libsqlite3.so"
        print(f"Building {out.name} (android_{arch}, API {android_api})...")
        run_cmd(
            [
                str(clang_path),
                "-O2",
                "-DNDEBUG",
                "-DSQLITE_ENABLE_RTREE",
                "-DSQLITE_ENABLE_FTS5",
                "-fPIC",
                "-shared",
                str(amalgamation),
                "-Wl,-soname,libsqlite3.so",
                "-ldl",
                "-lm",
                "-o",
                str(out),
            ],
            dry_run=dry_run,
        )
    else:
        out = output_dir / "sqlite3.android.a"
        print(f"Building {out.name} (android_{arch}, API {android_api})...")
        with tempfile.TemporaryDirectory(prefix=f"sqlite-android-{arch}-") as tmp_dir:
            obj_path = Path(tmp_dir) / "sqlite3.o"
            run_cmd(
                [
                    str(clang_path),
                    "-O2",
                    "-DNDEBUG",
                    "-DSQLITE_ENABLE_RTREE",
                    "-DSQLITE_ENABLE_FTS5",
                    "-fPIC",
                    "-c",
                    str(amalgamation),
                    "-o",
                    str(obj_path),
                ],
                dry_run=dry_run,
            )
            if not dry_run and out.exists():
                out.unlink()
            run_cmd([str(llvm_ar), "rcs", str(out), str(obj_path)], dry_run=dry_run)


def build_ios_static(
    amalgamation: Path,
    output_dir: Path,
    target: str,
    arch: str,
    ios_min_os: str,
    dry_run: bool = False,
) -> None:
    sdk = "iphoneos" if target == "ios" else "iphonesimulator"
    apple_arch = "arm64" if arch == "arm64" else "x86_64"
    min_flag = f"-miphoneos-version-min={ios_min_os}" if target == "ios" else f"-mios-simulator-version-min={ios_min_os}"
    out = output_dir / f"sqlite3.{target}.a"
    print(f"Building {out.name} ({sdk}, {apple_arch}, min {ios_min_os})...")

    if dry_run:
        sdk_path = f"<{sdk}-sdk-path>"
    else:
        sdk_path = run_cmd(["xcrun", "--sdk", sdk, "--show-sdk-path"], capture=True).stdout.strip()
        output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"sqlite-{target}-{arch}-") as tmp_dir:
        obj_path = Path(tmp_dir) / "sqlite3.o"
        run_cmd(
            [
                "xcrun",
                "--sdk",
                sdk,
                "clang",
                "-arch",
                apple_arch,
                min_flag,
                "-isysroot",
                sdk_path,
                "-O2",
                "-DNDEBUG",
                "-DSQLITE_ENABLE_RTREE",
                "-DSQLITE_ENABLE_FTS5",
                "-fPIC",
                "-c",
                str(amalgamation),
                "-o",
                str(obj_path),
            ],
            dry_run=dry_run,
        )
        if not dry_run and out.exists():
            out.unlink()
        run_cmd(
            ["xcrun", "--sdk", sdk, "libtool", "-static", "-o", str(out), str(obj_path)],
            dry_run=dry_run,
        )


def build_windows(
    amalgamation: Path,
    output_dir: Path,
    arch: str,
    mode: str,
    cl_path: str,
    link_path: str | None,
    lib_path: str | None,
    dry_run: bool = False,
) -> None:
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"sqlite_{mode}_{arch}_") as tmp_dir:
        obj_path = Path(tmp_dir) / "sqlite3.obj"
        if mode == "shared":
            if not link_path:
                raise SystemExit("MSVC linker path was not resolved")
            print("Building sqlite3.dll and sqlite3_shared.lib...")
            run_cmd(
                [
                    cl_path,
                    "/nologo",
                    "/O2",
                    "/DSQLITE_ENABLE_RTREE",
                    "/DSQLITE_ENABLE_FTS5",
                    "/DSQLITE_API=__declspec(dllexport)",
                    "/c",
                    str(amalgamation),
                    f"/Fo{obj_path}",
                ],
                dry_run=dry_run,
            )
            run_cmd(
                [
                    link_path,
                    "/DLL",
                    "/NOLOGO",
                    f"/OUT:{output_dir / 'sqlite3.dll'}",
                    f"/IMPLIB:{output_dir / 'sqlite3_shared.lib'}",
                    str(obj_path),
                ],
                dry_run=dry_run,
            )
        else:
            if not lib_path:
                raise SystemExit("MSVC librarian path was not resolved")
            print("Building sqlite3.lib...")
            run_cmd(
                [
                    cl_path,
                    "/nologo",
                    "/O2",
                    "/DSQLITE_ENABLE_RTREE",
                    "/DSQLITE_ENABLE_FTS5",
                    "/c",
                    str(amalgamation),
                    f"/Fo{obj_path}",
                ],
                dry_run=dry_run,
            )
            run_cmd(
                [
                    lib_path,
                    "/nologo",
                    f"/OUT:{output_dir / 'sqlite3.lib'}",
                    str(obj_path),
                ],
                dry_run=dry_run,
            )


def verify_artifacts(output_dir: Path, platform_tag: str, mode: str) -> None:
    artifacts = expected_artifacts(output_dir, platform_tag, mode)
    missing_or_empty: list[Path] = []
    for path in artifacts:
        if not path.is_file() or path.stat().st_size == 0:
            missing_or_empty.append(path)
    if missing_or_empty:
        formatted = "\n".join(f"  - {path}" for path in missing_or_empty)
        raise SystemExit(f"Missing or empty artifacts:\n{formatted}")
    for path in artifacts:
        print(f"Verified {path} ({path.stat().st_size} bytes)")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build SQLite native libraries for odin-sqlite3.")
    parser.add_argument(
        "--target",
        choices=("host", "android", "ios", "iossim"),
        default="host",
        help="Target platform to build or verify (default: host).",
    )
    parser.add_argument(
        "--mode",
        choices=("all", "shared", "static"),
        default=None,
        help="Build mode (default: all on host/android, static on ios/iossim).",
    )
    parser.add_argument(
        "--arch",
        default=None,
        help="Target architecture override (x64 or arm64; auto-detected on host, arm64 on mobile).",
    )
    parser.add_argument(
        "--android-api",
        default=os.environ.get("ANDROID_API", "34"),
        help="Android API level (default: ANDROID_API or 34).",
    )
    parser.add_argument(
        "--ios-min-os",
        default=os.environ.get("IOS_MIN_OS") or os.environ.get("IOS_SIM_MIN") or "18.0",
        help="Minimum iOS / iOS Simulator deployment target (default: IOS_MIN_OS, IOS_SIM_MIN, or 18.0).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=os.cpu_count() or 1,
        help="Number of parallel build jobs (default: CPU count).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify expected artifacts exist and are non-empty without building.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print build commands without running them.",
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    base_dir = Path(__file__).resolve().parent
    host_os = detect_os()
    arch = resolve_arch(host_os, args.target, args.arch)
    mode = resolve_mode(args.target, args.mode)
    platform_tag = host_os if args.target == "host" else args.target
    output_dir = base_dir / f"{platform_tag}_{arch}"

    if args.verify_only:
        verify_artifacts(output_dir, platform_tag, mode)
        return 0

    if args.target in {"ios", "iossim"} and host_os != "darwin":
        raise SystemExit(f"Target {args.target} requires a macOS host")

    repository = os.environ.get("SQLITE_REPOSITORY") or DEFAULT_SQLITE_REPOSITORY
    revision = os.environ.get("SQLITE_REVISION") or DEFAULT_SQLITE_REVISION
    expected_commit = os.environ.get("SQLITE_COMMIT") or DEFAULT_SQLITE_COMMIT

    source_dir = base_dir / "sqlite"
    ensure_upstream_source(source_dir, repository, revision, expected_commit, dry_run=args.dry_run)

    modes = ("shared", "static") if mode == "all" else (mode,)
    cc = os.environ.get("CC") or "cc"
    ar = os.environ.get("AR") or "ar"
    make_cmd = os.environ.get("MAKE") or "make"
    tclsh = os.environ.get("TCLSH") or "tclsh"

    cl_path = ""
    link_path: str | None = None
    lib_path: str | None = None
    if args.target == "host" and host_os == "windows":
        if args.dry_run:
            cl_path, link_path, lib_path = "cl.exe", "link.exe", "lib.exe"
        else:
            cl_path, link_path, lib_path = resolve_msvc_tools(modes)
    elif args.target == "host" and not args.dry_run:
        require_command(cc)
        require_command(make_cmd)
        require_command(tclsh)
        if "static" in modes:
            require_command(ar)
    elif not args.dry_run and not (source_dir / "sqlite3.c").is_file():
        if host_os == "windows":
            require_command("nmake")
        else:
            require_command(cc)
            require_command(make_cmd)
            require_command(tclsh)

    amalgamation = generate_amalgamation(source_dir, host_os, cc, make_cmd, dry_run=args.dry_run)

    for item in modes:
        if args.target == "android":
            build_android(amalgamation, output_dir, arch, item, args.android_api, dry_run=args.dry_run)
        elif args.target in {"ios", "iossim"}:
            build_ios_static(amalgamation, output_dir, args.target, arch, args.ios_min_os, dry_run=args.dry_run)
        elif host_os == "windows":
            build_windows(amalgamation, output_dir, arch, item, cl_path, link_path, lib_path, dry_run=args.dry_run)
        elif item == "shared":
            build_shared_unix(amalgamation, output_dir, host_os, cc, dry_run=args.dry_run)
        else:
            build_static_unix(amalgamation, output_dir, host_os, cc, ar, dry_run=args.dry_run)

    if not args.dry_run:
        verify_artifacts(output_dir, platform_tag, mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

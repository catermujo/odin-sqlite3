#include "sqlite3.h"
#include <stdio.h>

int main(void) {
    sqlite3 *database = NULL;
    sqlite3_stmt *statement = NULL;
    int count = 0;

    if (sqlite3_libversion_number() != 3045001) return 9;
    if (!sqlite3_compileoption_used("ENABLE_FTS5")) return 10;
    if (sqlite3_open(":memory:", &database) != SQLITE_OK) return 11;
    if (sqlite3_exec(database, "CREATE VIRTUAL TABLE documents USING fts5(title, body);"
                               "INSERT INTO documents VALUES('Search notes', 'ranked document search');"
                               "INSERT INTO documents VALUES('Other notes', 'unrelated text');",
                     NULL, NULL, NULL) != SQLITE_OK) return 12;
    if (sqlite3_prepare_v2(database,
                          "SELECT count(*) FROM documents WHERE documents MATCH ? ORDER BY bm25(documents)",
                          -1, &statement, NULL) != SQLITE_OK) return 13;
    if (sqlite3_bind_text(statement, 1, "search", -1, SQLITE_STATIC) != SQLITE_OK) return 14;
    if (sqlite3_step(statement) != SQLITE_ROW) return 15;
    count = sqlite3_column_int(statement, 0);
    sqlite3_finalize(statement);
    sqlite3_close(database);
    printf("version=%d ENABLE_FTS5=1 query_count=%d\n", sqlite3_libversion_number(), count);
    return count == 1 ? 0 : 16;
}

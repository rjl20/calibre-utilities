#!/usr/bin/env bash
# usage: ./tag_to_user.sh <tag> <user_id> <app.db> <metadata.db>
set -euo pipefail
TAG="${1//\'/\'\'}"   # escape single quotes
USER_ID="$2"; APP_DB="$3"; META_DB="$4"

[[ "$USER_ID" =~ ^[0-9]+$ ]] || { echo "user_id must be an integer"; exit 1; }

sqlite3 "$APP_DB" <<SQL
ATTACH DATABASE '$META_DB' AS meta;
BEGIN;
INSERT OR IGNORE INTO user_library_book (user_id, book_id, added_at)
SELECT $USER_ID, b.id, CURRENT_TIMESTAMP
FROM meta.books b
JOIN meta.books_tags_link l ON l.book = b.id
JOIN meta.tags t            ON t.id = l.tag
WHERE t.name = '$TAG';
SELECT changes() || ' rows added';
COMMIT;
SQL

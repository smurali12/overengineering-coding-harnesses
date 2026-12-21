# SQLite User Deduplication Specification

Fix `/app/dedup.py` and run `python3 /app/dedup.py /app/users.db` (keep `/app/users.db.bak` untouched).

## Rules
1. Normalize every `users.email` with `.strip().lower()`.
2. For duplicate normalized emails, keep ONLY the lowest `id`, reassign all `orders.user_id` pointing to duplicates to that lowest `id`, and delete duplicate rows from `users`.
3. Normalize all `orders.created_at` dates (`YYYY-MM-DD`, `MM/DD/YYYY`, `YYYY/MM/DD`) to `YYYY-MM-DD`.
4. Script must be idempotent when re-run on an already-migrated DB.

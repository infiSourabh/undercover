"""Reset the UnderCover database from the seed files."""

from backend.db import database_url, make_engine, seed, waiting_count


def reset() -> None:
    """Drop and reload every table, on SQLite or on Supabase."""
    engine = make_engine(database_url())
    seed(engine)
    print(f"Reset the queue: {waiting_count(engine)} claims waiting.")


if __name__ == "__main__":
    reset()

import os

from dotenv import load_dotenv
from langfuse import get_client

from agent.main import cli

if __name__ == "__main__":
    load_dotenv()
    cli()
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        get_client().flush()

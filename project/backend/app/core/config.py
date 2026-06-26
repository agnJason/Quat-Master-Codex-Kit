"""Application configuration."""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Base paths
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

# Database
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    f"sqlite:///{DATA_DIR}/quat_master.db"
)

# Redis
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Data source config
MOOTDX_HOST = os.getenv("MOOTDX_HOST", "119.147.212.81")
MOOTDX_PORT = int(os.getenv("MOOTDX_PORT", "7709"))

# Throttle settings (seconds between requests)
REQUEST_INTERVAL = float(os.getenv("REQUEST_INTERVAL", "1.0"))

# Existing data path (from astock-advisor)
EXISTING_DATA_PATH = Path(os.getenv(
    "EXISTING_DATA_PATH",
    str(DATA_DIR / "external" / "astock.db")
))

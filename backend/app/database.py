import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://cheese:cheese_dev@localhost:5432/cheese"
)

engine = create_engine(
    DATABASE_URL, pool_pre_ping=True, connect_args={"options": "-c timezone=UTC"}
)
Session = sessionmaker(bind=engine)

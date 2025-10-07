from database.db import Base, engine
from database.models import Account, ScheduledPost, PostingHistory, RollingMetric, PlatformUploadAttempt


def create_tables():
    Base.metadata.create_all(bind=engine)
    print("Database tables created successfully!")


def drop_tables():
    Base.metadata.drop_all(bind=engine)
    print("Database tables dropped successfully!")


if __name__ == "__main__":
    create_tables()

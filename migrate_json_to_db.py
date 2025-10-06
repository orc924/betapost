import json
import uuid
from datetime import datetime
from dateutil import parser as dateparser
from sqlalchemy import text
from database import SessionLocal, Account, ScheduledPost, PostingHistory, RollingMetric

ACCOUNT_NAMESPACE = uuid.UUID('12345678-1234-5678-1234-567812345678')
HISTORY_NAMESPACE = uuid.UUID('87654321-4321-8765-4321-876543218765')


def parse_timestamp(ts_str):
    """Parse timestamp string to timezone-aware datetime"""
    if not ts_str:
        return None
    return dateparser.parse(ts_str)


def create_deterministic_uuid(namespace, *args):
    """Create deterministic UUID from multiple arguments"""
    combined = '|'.join(str(arg) for arg in args)
    return uuid.uuid5(namespace, combined)


def migrate_accounts(session):
    """Migrate accounts from JSON to database"""
    print("\n=== Migrating Accounts ===")
    
    with open('logs/accounts.json', 'r') as f:
        accounts_data = json.load(f)
    
    print(f"Found {len(accounts_data)} accounts in JSON")
    
    migrated = 0
    skipped = 0
    
    for username, account_data in accounts_data.items():
        account_id = uuid.uuid5(ACCOUNT_NAMESPACE, username)
        created_at = parse_timestamp(account_data.get('created_at'))
        
        try:
            session.execute(text("""
                INSERT INTO accounts (id, username, kpi_limit, instant_folder_id, scheduled_folder_id, posted_folder_id, platforms, created_at)
                VALUES (:id, :username, :kpi_limit, :instant_folder_id, :scheduled_folder_id, :posted_folder_id, :platforms, :created_at)
                ON CONFLICT (id) DO NOTHING
            """), {
                'id': account_id,
                'username': account_data['username'],
                'kpi_limit': account_data.get('kpi_limit', 10),
                'instant_folder_id': account_data.get('instant_folder_id'),
                'scheduled_folder_id': account_data.get('scheduled_folder_id'),
                'posted_folder_id': account_data.get('posted_folder_id'),
                'platforms': account_data.get('platforms', []),
                'created_at': created_at or datetime.utcnow()
            })
            
            if session.execute(text("SELECT 1 FROM accounts WHERE id = :id"), {'id': account_id}).fetchone():
                migrated += 1
                print(f"  ✓ Migrated account: {username}")
            else:
                skipped += 1
                print(f"  - Skipped account (already exists): {username}")
        except Exception as e:
            print(f"  ✗ Error migrating account {username}: {e}")
            raise
    
    print(f"Migrated: {migrated}, Skipped: {skipped}")
    return migrated


def migrate_scheduled_posts(session):
    """Migrate scheduled posts from JSON to database"""
    print("\n=== Migrating Scheduled Posts ===")
    
    with open('logs/scheduled_posts.json', 'r') as f:
        posts_data = json.load(f)
    
    print(f"Found {len(posts_data)} scheduled posts in JSON")
    
    username_to_id = {}
    for username, account_id in session.query(Account.username, Account.id).all():
        username_to_id[username] = account_id
    
    migrated = 0
    skipped = 0
    
    for post_data in posts_data:
        username = post_data['username']
        account_id = username_to_id.get(username)
        
        if not account_id:
            print(f"  ✗ Account not found for username: {username}")
            continue
        
        post_id = uuid.UUID(post_data['id'])
        scheduled_at = parse_timestamp(post_data.get('scheduled_at'))
        created_at = parse_timestamp(post_data.get('created_at'))
        posted_at = parse_timestamp(post_data.get('posted_at'))
        processing_started_at = parse_timestamp(post_data.get('processing_started_at'))
        
        try:
            session.execute(text("""
                INSERT INTO scheduled_posts (id, account_id, drive_file_id, filename, scheduled_at, created_at, posted_at, processing_started_at, status, platforms, post_metadata)
                VALUES (:id, :account_id, :drive_file_id, :filename, :scheduled_at, :created_at, :posted_at, :processing_started_at, :status, :platforms, :post_metadata)
                ON CONFLICT (id) DO NOTHING
            """), {
                'id': post_id,
                'account_id': account_id,
                'drive_file_id': post_data['drive_file_id'],
                'filename': post_data['filename'],
                'scheduled_at': scheduled_at,
                'created_at': created_at or datetime.utcnow(),
                'posted_at': posted_at,
                'processing_started_at': processing_started_at,
                'status': post_data.get('status', 'pending'),
                'platforms': post_data.get('platforms', []),
                'post_metadata': '{}'
            })
            
            if session.execute(text("SELECT 1 FROM scheduled_posts WHERE id = :id"), {'id': post_id}).fetchone():
                migrated += 1
                print(f"  ✓ Migrated post: {post_data['filename']} for {username}")
            else:
                skipped += 1
                print(f"  - Skipped post (already exists): {post_data['filename']}")
        except Exception as e:
            print(f"  ✗ Error migrating post {post_data['filename']}: {e}")
            raise
    
    print(f"Migrated: {migrated}, Skipped: {skipped}")
    return migrated


def migrate_posting_history(session):
    """Migrate posting history from JSON to database"""
    print("\n=== Migrating Posting History ===")
    
    with open('logs/posting_history.json', 'r') as f:
        history_data = json.load(f)
    
    posts = history_data.get('posts', [])
    print(f"Found {len(posts)} posting history entries in JSON")
    
    username_to_id = {}
    for username, account_id in session.query(Account.username, Account.id).all():
        username_to_id[username] = account_id
    
    drive_to_post_id = {}
    for drive_file_id, post_id in session.query(ScheduledPost.drive_file_id, ScheduledPost.id).all():
        drive_to_post_id[drive_file_id] = post_id
    
    migrated = 0
    skipped = 0
    
    for post_data in posts:
        username = post_data['username']
        account_id = username_to_id.get(username)
        
        if not account_id:
            print(f"  ✗ Account not found for username: {username}")
            continue
        
        drive_file_id = post_data.get('drive_file_id', '')
        scheduled_post_id = drive_to_post_id.get(drive_file_id)
        timestamp = parse_timestamp(post_data.get('timestamp'))
        
        history_id = create_deterministic_uuid(
            HISTORY_NAMESPACE,
            username,
            drive_file_id,
            post_data.get('timestamp', '')
        )
        
        try:
            session.execute(text("""
                INSERT INTO posting_history (id, scheduled_post_id, account_id, timestamp, video_filename, drive_file_id, platforms, success, response)
                VALUES (:id, :scheduled_post_id, :account_id, :timestamp, :video_filename, :drive_file_id, :platforms, :success, :response)
                ON CONFLICT (id) DO NOTHING
            """), {
                'id': history_id,
                'scheduled_post_id': scheduled_post_id,
                'account_id': account_id,
                'timestamp': timestamp or datetime.utcnow(),
                'video_filename': post_data.get('video', ''),
                'drive_file_id': drive_file_id,
                'platforms': post_data.get('platforms', []),
                'success': post_data.get('success', False),
                'response': json.dumps(post_data.get('response', {}))
            })
            
            if session.execute(text("SELECT 1 FROM posting_history WHERE id = :id"), {'id': history_id}).fetchone():
                migrated += 1
                print(f"  ✓ Migrated history: {post_data.get('video')} for {username}")
            else:
                skipped += 1
                print(f"  - Skipped history (already exists): {post_data.get('video')}")
        except Exception as e:
            print(f"  ✗ Error migrating history for {post_data.get('video')}: {e}")
            raise
    
    print(f"Migrated: {migrated}, Skipped: {skipped}")
    return migrated


def migrate_rolling_metrics(session):
    """Migrate rolling metrics from JSON to database"""
    print("\n=== Migrating Rolling Metrics ===")
    
    with open('logs/rolling_metrics.json', 'r') as f:
        metrics_data = json.load(f)
    
    username_to_id = {}
    for username, account_id in session.query(Account.username, Account.id).all():
        username_to_id[username] = account_id
    
    total_metrics = 0
    for username, platforms in metrics_data.items():
        for platform, timestamps in platforms.items():
            total_metrics += len(timestamps)
    
    print(f"Found {total_metrics} rolling metric entries in JSON")
    
    migrated = 0
    skipped = 0
    
    for username, platforms in metrics_data.items():
        account_id = username_to_id.get(username)
        
        if not account_id:
            print(f"  ✗ Account not found for username: {username}")
            continue
        
        for platform, timestamps in platforms.items():
            for ts_str in timestamps:
                posted_at = parse_timestamp(ts_str)
                
                try:
                    result = session.execute(text("""
                        INSERT INTO rolling_metrics (account_id, platform, posted_at)
                        VALUES (:account_id, :platform, :posted_at)
                        ON CONFLICT (account_id, platform, posted_at) DO NOTHING
                        RETURNING id
                    """), {
                        'account_id': account_id,
                        'platform': platform,
                        'posted_at': posted_at
                    })
                    
                    if result.fetchone():
                        migrated += 1
                        print(f"  ✓ Migrated metric: {username}/{platform}/{ts_str}")
                    else:
                        skipped += 1
                        print(f"  - Skipped metric (already exists): {username}/{platform}/{ts_str}")
                except Exception as e:
                    print(f"  ✗ Error migrating metric {username}/{platform}/{ts_str}: {e}")
                    raise
    
    print(f"Migrated: {migrated}, Skipped: {skipped}")
    return migrated


def validate_migration(session):
    """Validate migration by comparing counts"""
    print("\n=== Validation ===")
    
    with open('logs/accounts.json', 'r') as f:
        json_accounts = len(json.load(f))
    
    with open('logs/scheduled_posts.json', 'r') as f:
        json_posts = len(json.load(f))
    
    with open('logs/posting_history.json', 'r') as f:
        json_history = len(json.load(f).get('posts', []))
    
    with open('logs/rolling_metrics.json', 'r') as f:
        metrics_data = json.load(f)
        json_metrics = sum(len(timestamps) for platforms in metrics_data.values() for timestamps in platforms.values())
    
    db_accounts = session.query(Account).count()
    db_posts = session.query(ScheduledPost).count()
    db_history = session.query(PostingHistory).count()
    db_metrics = session.query(RollingMetric).count()
    
    print(f"\nAccounts:")
    print(f"  JSON: {json_accounts}")
    print(f"  DB:   {db_accounts}")
    print(f"  {'✓ Match' if json_accounts == db_accounts else '✗ Mismatch'}")
    
    print(f"\nScheduled Posts:")
    print(f"  JSON: {json_posts}")
    print(f"  DB:   {db_posts}")
    print(f"  {'✓ Match' if json_posts == db_posts else '✗ Mismatch'}")
    
    print(f"\nPosting History:")
    print(f"  JSON: {json_history}")
    print(f"  DB:   {db_history}")
    print(f"  {'✓ Match' if json_history == db_history else '✗ Mismatch'}")
    
    print(f"\nRolling Metrics:")
    print(f"  JSON: {json_metrics}")
    print(f"  DB:   {db_metrics}")
    print(f"  {'✓ Match' if json_metrics == db_metrics else '✗ Mismatch'}")
    
    all_match = (
        json_accounts == db_accounts and
        json_posts == db_posts and
        json_history == db_history and
        json_metrics == db_metrics
    )
    
    return all_match


def main():
    """Main migration function"""
    print("=" * 60)
    print("Starting JSON to PostgreSQL Migration")
    print("=" * 60)
    
    session = SessionLocal()
    
    try:
        migrate_accounts(session)
        session.commit()
        
        migrate_scheduled_posts(session)
        session.commit()
        
        migrate_posting_history(session)
        session.commit()
        
        migrate_rolling_metrics(session)
        session.commit()
        
        all_match = validate_migration(session)
        
        print("\n" + "=" * 60)
        if all_match:
            print("✓ Migration completed successfully!")
            print("  All data migrated and counts match.")
        else:
            print("⚠ Migration completed with warnings")
            print("  Some counts don't match - please review above.")
        print("=" * 60)
        
    except Exception as e:
        print(f"\n✗ Migration failed: {e}")
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()

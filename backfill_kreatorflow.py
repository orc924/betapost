#!/usr/bin/env python3
"""
Emergency backfill script for kreatorflow - finds all unposted videos and schedules them
"""
import os
import sys
from datetime import datetime, timedelta
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from sqlalchemy.orm import Session
from database.db import SessionLocal
from database.models import Account, ScheduledPost, PostingHistory, PlatformUploadAttempt
import uuid

def get_drive_service():
    """Get authenticated Google Drive service"""
    token_path = os.path.join(os.getcwd(), 'token.json')
    if not os.path.exists(token_path):
        # Try data directory
        token_path = 'data/token.json'
    creds = Credentials.from_authorized_user_file(token_path)
    return build('drive', 'v3', credentials=creds)

def list_all_drive_videos(service, folder_id):
    """Recursively list ALL videos in Drive folder"""
    all_videos = []
    
    def scan_folder(fid, path=""):
        query = f"'{fid}' in parents and trashed=false"
        results = service.files().list(
            q=query,
            fields="files(id, name, mimeType)",
            pageSize=1000
        ).execute()
        
        items = results.get('files', [])
        for item in items:
            if item['mimeType'] == 'application/vnd.google-apps.folder':
                # Skip "Posted" folders
                if item['name'].lower() != 'posted':
                    scan_folder(item['id'], path + "/" + item['name'])
            elif item['mimeType'].startswith('video/') or item['name'].lower().endswith(('.mp4', '.mov', '.avi')):
                all_videos.append({
                    'id': item['id'],
                    'name': item['name'],
                    'path': path
                })
    
    scan_folder(folder_id)
    return all_videos

def get_posted_file_ids(session, account_id):
    """Get all file IDs that have been posted"""
    posted_ids = set()
    
    # From scheduled_posts
    scheduled = session.query(ScheduledPost.drive_file_id).filter(
        ScheduledPost.account_id == account_id
    ).all()
    posted_ids.update([s[0] for s in scheduled])
    
    # From posting_history
    history = session.query(PostingHistory.drive_file_id).filter(
        PostingHistory.account_id == account_id
    ).all()
    posted_ids.update([h[0] for h in history])
    
    # From platform_upload_attempts
    attempts = session.query(PlatformUploadAttempt.drive_file_id).filter(
        PlatformUploadAttempt.account_id == account_id
    ).all()
    posted_ids.update([a[0] for a in attempts])
    
    return posted_ids

def schedule_backfill(session, account, unposted_videos):
    """Schedule all unposted videos with accelerated timing"""
    print(f"\n📅 Scheduling {len(unposted_videos)} videos for {account.username}...")
    
    # Start scheduling from NOW + 2 minutes
    base_time = datetime.utcnow() + timedelta(minutes=2)
    
    # Schedule 10 per day with 2-hour intervals for fast catch-up
    posts_per_day = 10
    interval_minutes = 120  # 2 hours between posts
    
    scheduled_count = 0
    for i, video in enumerate(unposted_videos):
        scheduled_at = base_time + timedelta(minutes=i * interval_minutes)
        
        new_post = ScheduledPost(
            id=uuid.uuid4(),
            account_id=account.id,
            drive_file_id=video['id'],
            filename=video['name'],
            scheduled_at=scheduled_at,
            status='pending',
            platforms=account.platforms,
            created_at=datetime.utcnow()
        )
        
        session.add(new_post)
        scheduled_count += 1
        
        if (i + 1) % 10 == 0:
            print(f"  ✅ Scheduled {i + 1}/{len(unposted_videos)} videos...")
    
    session.commit()
    print(f"  🎉 Successfully scheduled {scheduled_count} videos!")
    return scheduled_count

def main():
    """Main backfill execution"""
    print("=" * 60)
    print("🚀 KREATORFLOW BACKFILL SCRIPT")
    print("=" * 60)
    
    # Get kreatorflow account
    with SessionLocal() as session:
        account = session.query(Account).filter(Account.username == 'kreatorflow').first()
        if not account:
            print("❌ Error: kreatorflow account not found!")
            return 1
        
        print(f"\n📋 Account: {account.username}")
        print(f"   Platforms: {account.platforms}")
        print(f"   Folder ID: {account.scheduled_folder_id}")
        
        if not account.scheduled_folder_id:
            print("❌ Error: No scheduled folder configured!")
            return 1
        
        # Get Drive service
        print("\n🔍 Scanning Google Drive folder...")
        service = get_drive_service()
        all_videos = list_all_drive_videos(service, account.scheduled_folder_id)
        print(f"   Found {len(all_videos)} total videos in Drive")
        
        # Get posted file IDs
        print("\n🔍 Checking database for posted videos...")
        posted_ids = get_posted_file_ids(session, account.id)
        print(f"   Found {len(posted_ids)} videos already posted")
        
        # Find unposted videos
        unposted = [v for v in all_videos if v['id'] not in posted_ids]
        print(f"\n📊 RESULT: {len(unposted)} videos need to be scheduled")
        
        if len(unposted) == 0:
            print("\n✅ All videos are already scheduled/posted!")
            return 0
        
        # Show sample of unposted videos
        print("\n📄 Sample of unposted videos:")
        for v in unposted[:10]:
            print(f"   - {v['name']}")
        if len(unposted) > 10:
            print(f"   ... and {len(unposted) - 10} more")
        
        # Confirm before scheduling
        print(f"\n⚠️  About to schedule {len(unposted)} videos with these platforms:")
        print(f"   {', '.join(account.platforms)}")
        print("\nStarting in 3 seconds...")
        import time
        time.sleep(3)
        
        # Schedule all unposted videos
        scheduled_count = schedule_backfill(session, account, unposted)
        
        print("\n" + "=" * 60)
        print(f"✅ BACKFILL COMPLETE!")
        print(f"   Scheduled: {scheduled_count} videos")
        print(f"   They will post automatically over the next few days")
        print("=" * 60)
        
        return 0

if __name__ == "__main__":
    sys.exit(main())

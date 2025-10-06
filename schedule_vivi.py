#!/usr/bin/env python3
"""Schedule Vivi videos"""
import sys
sys.path.insert(0, '/home/runner/workspace')

from scheduling_queue import SchedulingQueue
from google_drive_monitor import GoogleDriveMonitor
from account_manager import AccountManager
from config_replit import get_config_from_env, save_google_credentials_from_env

save_google_credentials_from_env()
config = get_config_from_env()

drive_monitor = GoogleDriveMonitor(config)
account_manager = AccountManager()

drive_link = "https://drive.google.com/drive/folders/1CG-v0iJ13Rxd249ixB08sh6f54JMu8gv?usp=drive_link"
folder_id = drive_monitor.extract_file_id_from_link(drive_link)

print(f"📁 Folder ID: {folder_id}")

account = account_manager.get_account('Vivi')
if not account:
    print("❌ Vivi account not found!")
    sys.exit(1)

print(f"✅ Account: Vivi")
print(f"   KPI Limit: {account.get('kpi_limit', 10)}")
print(f"   Platforms: {', '.join(account.get('platforms', []))}")

print(f"\n📥 Fetching videos from Google Drive (recursive scan)...")
files = drive_monitor.get_videos_from_folder(folder_id, recursive=True)
print(f"✅ Found {len(files)} video(s)")

drive_file_ids = [f['id'] for f in files]
filenames = [f['name'] for f in files]

scheduling_queue = SchedulingQueue()
platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])

print(f"\n📅 Scheduling videos for Vivi...")
results = scheduling_queue.schedule_posts(
    username='Vivi',
    drive_file_ids=drive_file_ids,
    filenames=filenames,
    platforms=platforms
)

print(f"\n✅ SCHEDULING COMPLETE!")
print(f"   Scheduled: {len(results)} videos")

if len(results) > 0:
    print(f"   First post: {results[0]['scheduled_at']}")
    print(f"   Last post: {results[-1]['scheduled_at']}")

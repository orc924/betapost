"""
One-time cleanup script to move posted videos to their "Posted" subfolders in Google Drive
"""

from google_drive_monitor import GoogleDriveMonitor
from database.models import ScheduledPost
from database.db import SessionLocal
from config_replit import get_config_from_env
from datetime import datetime, timedelta
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def main():
    logger.info("Starting cleanup script for posted videos...")
    
    config = get_config_from_env()
    drive_monitor = GoogleDriveMonitor(config)
    
    db = SessionLocal()
    
    total_found = 0
    successfully_moved = 0
    failed = 0
    already_in_posted = 0
    not_found_in_drive = 0
    
    try:
        cutoff_date = datetime.utcnow() - timedelta(days=7)
        posted_videos = db.query(ScheduledPost).filter(
            ScheduledPost.status == 'posted',
            ScheduledPost.scheduled_at >= cutoff_date
        ).all()
        
        total_found = len(posted_videos)
        logger.info(f"Found {total_found} posted videos from the last 7 days")
        
        for video in posted_videos:
            try:
                logger.info(f"Processing: {video.filename} (ID: {video.drive_file_id})")
                
                file_info = drive_monitor.get_file_info(video.drive_file_id)
                
                if not file_info:
                    logger.warning(f"File not found in Drive: {video.filename}")
                    not_found_in_drive += 1
                    continue
                
                parents = file_info.get('parents', [])
                if not parents:
                    logger.warning(f"No parent folder found for: {video.filename}")
                    failed += 1
                    continue
                
                parent_folder_id = parents[0]
                
                try:
                    parent_info = drive_monitor.service.files().get(
                        fileId=parent_folder_id,
                        fields='name'
                    ).execute()
                    parent_name = parent_info.get('name', '')
                    
                    if parent_name.lower() == 'posted':
                        logger.info(f"Already in Posted folder: {video.filename}")
                        already_in_posted += 1
                        continue
                except Exception as e:
                    logger.error(f"Error checking parent folder name: {e}")
                
                posted_folder_id = drive_monitor.get_or_create_posted_folder(parent_folder_id)
                
                if not posted_folder_id:
                    logger.error(f"Failed to create/get Posted folder for: {video.filename}")
                    failed += 1
                    continue
                
                success = drive_monitor.move_file_to_folder(video.drive_file_id, posted_folder_id)
                
                if success:
                    logger.info(f"Successfully moved: {video.filename}")
                    successfully_moved += 1
                else:
                    logger.error(f"Failed to move: {video.filename}")
                    failed += 1
                    
            except Exception as e:
                logger.error(f"Error processing {video.filename}: {e}")
                failed += 1
                continue
        
        logger.info("\n" + "="*60)
        logger.info("CLEANUP SUMMARY")
        logger.info("="*60)
        logger.info(f"Total posted videos found: {total_found}")
        logger.info(f"Successfully moved: {successfully_moved}")
        logger.info(f"Already in Posted folder: {already_in_posted}")
        logger.info(f"Not found in Drive: {not_found_in_drive}")
        logger.info(f"Failed to move: {failed}")
        logger.info("="*60)
        
    except Exception as e:
        logger.error(f"Fatal error in cleanup script: {e}")
        raise
    finally:
        db.close()
        logger.info("Cleanup script completed")

if __name__ == "__main__":
    main()

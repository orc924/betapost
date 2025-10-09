from database.db import SessionLocal
from database.models import PlatformUploadAttempt, Account, ScheduledPost
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
import logging
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class RetryManager:
    """
    Manages smart retry logic for failed platform uploads with exponential backoff.
    """
    
    @staticmethod
    def calculate_backoff_delay(attempt_number: int) -> timedelta:
        """
        Calculate exponential backoff delay based on attempt number.
        
        Args:
            attempt_number: The attempt number (1-indexed)
            
        Returns:
            timedelta: The backoff delay
            
        Backoff schedule:
            - Attempt 1: 5 minutes
            - Attempt 2: 15 minutes
            - Attempt 3: 1 hour
            - Attempt 4: 3 hours
            - Attempt 5+: 6 hours
        """
        backoff_map = {
            1: timedelta(minutes=5),
            2: timedelta(minutes=15),
            3: timedelta(hours=1),
            4: timedelta(hours=3),
        }
        
        return backoff_map.get(attempt_number, timedelta(hours=6))
    
    @staticmethod
    def get_successful_platforms_for_post(account_id: str, drive_file_id: str) -> List[str]:
        """
        Get list of platforms that have succeeded for a specific post.
        
        Args:
            account_id: The account UUID
            drive_file_id: The Google Drive file ID
            
        Returns:
            List of platform names that have at least one successful attempt
        """
        db = SessionLocal()
        try:
            successful_platforms_query = db.query(PlatformUploadAttempt.platform).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                    PlatformUploadAttempt.success == True
                )
            ).distinct()
            
            successful_platforms = [p[0] for p in successful_platforms_query.all()]
            
            logger.info(
                f"Successful platforms for account {account_id}, file {drive_file_id}: {successful_platforms}"
            )
            
            return successful_platforms
            
        except Exception as e:
            logger.error(f"Error getting successful platforms: {e}")
            return []
        finally:
            db.close()
    
    @staticmethod
    def get_failed_platforms_for_post(account_id: str, drive_file_id: str) -> List[str]:
        """
        Get list of platforms that need retry for a specific post.
        
        Args:
            account_id: The account UUID
            drive_file_id: The Google Drive file ID
            
        Returns:
            List of platform names that failed and haven't succeeded yet
        """
        db = SessionLocal()
        try:
            successful_platforms_query = db.query(PlatformUploadAttempt.platform).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                    PlatformUploadAttempt.success == True
                )
            ).distinct()
            
            successful_platforms = [p[0] for p in successful_platforms_query.all()]
            
            failed_platforms_query = db.query(PlatformUploadAttempt.platform).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                    PlatformUploadAttempt.success == False,
                    PlatformUploadAttempt.platform.notin_(successful_platforms) if successful_platforms else True
                )
            ).distinct()
            
            failed_platforms = [p[0] for p in failed_platforms_query.all()]
            
            logger.info(
                f"Failed platforms for account {account_id}, file {drive_file_id}: {failed_platforms} "
                f"(successful: {successful_platforms})"
            )
            
            return failed_platforms
            
        except Exception as e:
            logger.error(f"Error getting failed platforms: {e}")
            return []
        finally:
            db.close()
    
    @staticmethod
    def check_all_platforms_successful(account_id: str, drive_file_id: str, expected_platforms: List[str]) -> bool:
        """
        Check if ALL expected platforms have succeeded for a post.
        
        Args:
            account_id: The account UUID
            drive_file_id: The Google Drive file ID
            expected_platforms: List of platforms that should have succeeded
            
        Returns:
            bool: True only if ALL expected platforms have success=True attempts, False otherwise
        """
        db = SessionLocal()
        try:
            successful_platforms = RetryManager.get_successful_platforms_for_post(account_id, drive_file_id)
            
            for platform in expected_platforms:
                if platform not in successful_platforms:
                    logger.info(
                        f"Platform {platform} has not succeeded yet for account {account_id}, "
                        f"file {drive_file_id}. Successful: {successful_platforms}, Expected: {expected_platforms}"
                    )
                    return False
            
            logger.info(
                f"All expected platforms {expected_platforms} have succeeded for account {account_id}, "
                f"file {drive_file_id}"
            )
            return True
            
        except Exception as e:
            logger.error(f"Error checking if all platforms successful: {e}")
            return False
        finally:
            db.close()
    
    @staticmethod
    def should_retry_platform(account_id: str, drive_file_id: str, platform: str) -> bool:
        """
        Check if a specific platform should be retried for a post.
        
        Args:
            account_id: The account UUID
            drive_file_id: The Google Drive file ID
            platform: The platform name
            
        Returns:
            bool: True if should retry, False otherwise
        """
        db = SessionLocal()
        try:
            has_success = db.query(PlatformUploadAttempt).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                    PlatformUploadAttempt.platform == platform,
                    PlatformUploadAttempt.success == True
                )
            ).first()
            
            if has_success:
                logger.info(
                    f"Platform {platform} already succeeded for account {account_id}, "
                    f"file {drive_file_id} - no retry needed"
                )
                return False
            
            latest_attempt = db.query(PlatformUploadAttempt).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                    PlatformUploadAttempt.platform == platform
                )
            ).order_by(PlatformUploadAttempt.timestamp.desc()).first()
            
            if not latest_attempt:
                logger.info(
                    f"No attempts found for platform {platform}, account {account_id}, "
                    f"file {drive_file_id}"
                )
                return False
            
            backoff_delay = RetryManager.calculate_backoff_delay(latest_attempt.attempt_number)
            next_retry_time = latest_attempt.timestamp + backoff_delay
            current_time = datetime.now(timezone.utc)
            
            if current_time < next_retry_time:
                time_remaining = next_retry_time - current_time
                logger.info(
                    f"Too soon to retry platform {platform} for account {account_id}, "
                    f"file {drive_file_id}. Time remaining: {time_remaining}"
                )
                return False
            
            logger.info(
                f"Platform {platform} ready for retry (attempt {latest_attempt.attempt_number + 1}) "
                f"for account {account_id}, file {drive_file_id}"
            )
            return True
            
        except Exception as e:
            logger.error(f"Error checking retry status: {e}")
            return False
        finally:
            db.close()
    
    @staticmethod
    def get_posts_needing_retry(limit: int = 10) -> List[Dict]:
        """
        Get individual platform retry entries ready for retry.
        
        Returns individual platform entries where:
        - Platform has failed (no successful attempt yet)
        - Platform has attempt_number < 5
        - Next retry time has arrived (last_attempt_timestamp + backoff_delay <= NOW())
        
        Args:
            limit: Maximum number of platform retry entries to return (default: 10)
            
        Returns:
            List of dicts, one per platform needing retry:
            - account_id: UUID (str)
            - username: str
            - scheduled_post_id: UUID (str, optional)
            - drive_file_id: str
            - filename: str
            - platform: str (SINGLE platform)
            - attempt_number: int (current attempt number)
            - next_retry_time: datetime
        """
        db = SessionLocal()
        try:
            current_time = datetime.now(timezone.utc)
            
            latest_failed_attempts = db.query(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.platform,
                func.max(PlatformUploadAttempt.timestamp).label('latest_timestamp')
            ).filter(
                PlatformUploadAttempt.success == False
            ).group_by(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.platform
            ).subquery()
            
            query = db.query(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.scheduled_post_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.filename,
                PlatformUploadAttempt.platform,
                PlatformUploadAttempt.attempt_number,
                PlatformUploadAttempt.timestamp,
                PlatformUploadAttempt.error_reason,
                Account.username
            ).select_from(PlatformUploadAttempt).join(
                latest_failed_attempts,
                and_(
                    PlatformUploadAttempt.account_id == latest_failed_attempts.c.account_id,
                    PlatformUploadAttempt.drive_file_id == latest_failed_attempts.c.drive_file_id,
                    PlatformUploadAttempt.platform == latest_failed_attempts.c.platform,
                    PlatformUploadAttempt.timestamp == latest_failed_attempts.c.latest_timestamp
                )
            ).join(
                Account,
                PlatformUploadAttempt.account_id == Account.id
            ).outerjoin(
                ScheduledPost,
                PlatformUploadAttempt.scheduled_post_id == ScheduledPost.id
            )
            
            results = []
            rescheduled_posts = set()
            
            for row in query.all():
                # Skip if post is scheduled for future (respect 24h reschedule)
                if row.scheduled_post_id:
                    # Get the scheduled post
                    scheduled_post = db.query(ScheduledPost).filter(
                        ScheduledPost.id == row.scheduled_post_id
                    ).first()
                    
                    if scheduled_post and scheduled_post.scheduled_at > current_time:
                        logger.info(f"Skipping {row.filename} - scheduled for future: {scheduled_post.scheduled_at}")
                        continue
                
                has_success = db.query(PlatformUploadAttempt).filter(
                    and_(
                        PlatformUploadAttempt.account_id == row.account_id,
                        PlatformUploadAttempt.drive_file_id == row.drive_file_id,
                        PlatformUploadAttempt.platform == row.platform,
                        PlatformUploadAttempt.success == True
                    )
                ).first()
                
                if has_success:
                    continue
                
                if row.attempt_number >= 5:
                    post_key = (str(row.account_id), row.drive_file_id)
                    if post_key not in rescheduled_posts:
                        logger.info(
                            f"Post reached 5 attempts - rescheduling for 24h later: "
                            f"{row.filename} for {row.username} on {row.platform}"
                        )
                        RetryManager.reschedule_post_and_reset_attempts(
                            str(row.account_id),
                            row.drive_file_id,
                            str(row.scheduled_post_id) if row.scheduled_post_id else None
                        )
                        rescheduled_posts.add(post_key)
                    continue
                
                next_retry = None
                
                if row.error_reason and "Daily limit - rescheduled for" in row.error_reason:
                    try:
                        retry_time_str = row.error_reason.split("Daily limit - rescheduled for ")[1]
                        from dateutil import parser
                        next_retry = parser.isoparse(retry_time_str)
                        
                        if next_retry.tzinfo is None:
                            import pytz
                            next_retry = pytz.timezone('Asia/Bangkok').localize(next_retry)
                        
                        logger.debug(
                            f"Found scheduled retry for {row.platform}: {next_retry} "
                            f"(current: {current_time})"
                        )
                    except Exception as e:
                        logger.warning(
                            f"Failed to parse scheduled retry time from error_reason: {row.error_reason}. "
                            f"Error: {e}. Using backoff delay instead."
                        )
                        backoff_delay = RetryManager.calculate_backoff_delay(row.attempt_number)
                        next_retry = row.timestamp + backoff_delay
                else:
                    backoff_delay = RetryManager.calculate_backoff_delay(row.attempt_number)
                    next_retry = row.timestamp + backoff_delay
                
                if next_retry and next_retry <= current_time:
                    results.append({
                        'account_id': str(row.account_id),
                        'username': row.username,
                        'scheduled_post_id': str(row.scheduled_post_id) if row.scheduled_post_id else None,
                        'drive_file_id': row.drive_file_id,
                        'filename': row.filename,
                        'platform': row.platform,
                        'attempt_number': row.attempt_number,
                        'next_retry_time': next_retry
                    })
            
            results.sort(key=lambda x: x['next_retry_time'])
            results = results[:limit]
            
            logger.info(f"Found {len(results)} platform retry entries (limit: {limit})")
            for result in results:
                logger.debug(
                    f"Platform retry needed: {result['filename']} for account {result['username']}, "
                    f"platform: {result['platform']}, "
                    f"attempt: {result['attempt_number']}, "
                    f"next retry: {result['next_retry_time']}"
                )
            
            return results
            
        except Exception as e:
            logger.error(f"Error getting platform retry entries: {e}", exc_info=True)
            return []
        finally:
            db.close()
    
    @staticmethod
    def get_active_failures(limit: int = 20) -> List[Dict]:
        """
        Get current active failures (still retrying, not yet succeeded).
        
        Returns failures where:
        - Platform has not succeeded yet (no successful attempt)
        - Platform attempt_number < 5 (not permanently failed)
        - Includes calculated next_retry_time
        
        Args:
            limit: Maximum number of failures to return (default: 20)
            
        Returns:
            List of dicts with:
            - username: str
            - filename: str
            - platform: str
            - error_reason: str
            - attempt_number: int
            - last_attempt_time: datetime
            - next_retry_time: datetime
        """
        db = SessionLocal()
        try:
            current_time = datetime.now(timezone.utc)
            
            # Get latest failed attempts per account/file/platform
            latest_failed_attempts = db.query(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.platform,
                func.max(PlatformUploadAttempt.timestamp).label('latest_timestamp')
            ).filter(
                PlatformUploadAttempt.success == False
            ).group_by(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.platform
            ).subquery()
            
            # Query for active failures with account and scheduled post info
            query = db.query(
                PlatformUploadAttempt.account_id,
                PlatformUploadAttempt.scheduled_post_id,
                PlatformUploadAttempt.drive_file_id,
                PlatformUploadAttempt.filename,
                PlatformUploadAttempt.platform,
                PlatformUploadAttempt.attempt_number,
                PlatformUploadAttempt.timestamp,
                PlatformUploadAttempt.error_reason,
                Account.username,
                ScheduledPost.scheduled_at
            ).select_from(PlatformUploadAttempt).join(
                latest_failed_attempts,
                and_(
                    PlatformUploadAttempt.account_id == latest_failed_attempts.c.account_id,
                    PlatformUploadAttempt.drive_file_id == latest_failed_attempts.c.drive_file_id,
                    PlatformUploadAttempt.platform == latest_failed_attempts.c.platform,
                    PlatformUploadAttempt.timestamp == latest_failed_attempts.c.latest_timestamp
                )
            ).join(
                Account,
                PlatformUploadAttempt.account_id == Account.id
            ).outerjoin(
                ScheduledPost,
                PlatformUploadAttempt.scheduled_post_id == ScheduledPost.id
            )
            
            results = []
            for row in query.all():
                # Check if this platform has succeeded (skip if it has)
                has_success = db.query(PlatformUploadAttempt).filter(
                    and_(
                        PlatformUploadAttempt.account_id == row.account_id,
                        PlatformUploadAttempt.drive_file_id == row.drive_file_id,
                        PlatformUploadAttempt.platform == row.platform,
                        PlatformUploadAttempt.success == True
                    )
                ).first()
                
                if has_success:
                    continue
                
                # Calculate next retry time
                backoff_delay = RetryManager.calculate_backoff_delay(row.attempt_number)
                next_retry = row.timestamp + backoff_delay
                
                results.append({
                    'username': row.username,
                    'filename': row.filename,
                    'platform': row.platform,
                    'error_reason': row.error_reason or 'Unknown error',
                    'attempt_number': row.attempt_number,
                    'last_attempt_time': row.timestamp,
                    'next_retry_time': next_retry
                })
            
            # Sort by next retry time (soonest first) and limit
            results.sort(key=lambda x: x['next_retry_time'])
            results = results[:limit]
            
            logger.info(f"Found {len(results)} active failures (limit: {limit})")
            
            return results
            
        except Exception as e:
            logger.error(f"Error getting active failures: {e}", exc_info=True)
            return []
        finally:
            db.close()
    
    @staticmethod
    def reschedule_post_and_reset_attempts(account_id: str, drive_file_id: str, scheduled_post_id: str = None) -> bool:
        """
        Reschedule a post for 24 hours later and reset all platform attempt counters.
        
        This is called when a post has reached 5 attempts on any platform to give it
        a fresh start after 24 hours instead of marking it as permanently failed.
        
        Args:
            account_id: The account UUID
            drive_file_id: The Google Drive file ID
            scheduled_post_id: The scheduled post UUID (optional, for scheduled posts only)
            
        Returns:
            bool: True if rescheduled successfully, False otherwise
        """
        db = SessionLocal()
        try:
            if scheduled_post_id:
                scheduled_post = db.query(ScheduledPost).filter(
                    ScheduledPost.id == scheduled_post_id
                ).first()
                
                if scheduled_post:
                    new_scheduled_time = datetime.now(timezone.utc) + timedelta(hours=24)
                    scheduled_post.scheduled_at = new_scheduled_time
                    scheduled_post.status = 'pending'
                    logger.info(
                        f"Rescheduled post {scheduled_post_id} for {new_scheduled_time} "
                        f"(24h from now) after reaching 5 attempts"
                    )
            
            deleted_count = db.query(PlatformUploadAttempt).filter(
                and_(
                    PlatformUploadAttempt.account_id == account_id,
                    PlatformUploadAttempt.drive_file_id == drive_file_id
                )
            ).delete()
            
            db.commit()
            
            logger.info(
                f"Reset {deleted_count} platform attempts for account {account_id}, "
                f"file {drive_file_id} - fresh start after 5 attempts"
            )
            
            return True
            
        except Exception as e:
            db.rollback()
            logger.error(f"Error rescheduling post and resetting attempts: {e}", exc_info=True)
            return False
        finally:
            db.close()

"""
Scheduling Queue
Manages scheduled video posts with randomized time slots
"""

import os
import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import pytz
import random
import uuid as uuid_lib
from account_manager import AccountManager
from database import SessionLocal, ScheduledPost, PostingHistory, Account
from sqlalchemy.exc import SQLAlchemyError


class SchedulingQueue:
    """Manages queue of scheduled video posts"""
    
    def __init__(self, queue_file: str = "logs/scheduled_posts.json"):
        self.logger = logging.getLogger('SchedulingQueue')
        self.ny_tz = pytz.timezone('Asia/Bangkok')
    
    def _load_queue(self) -> List[Dict]:
        """Load scheduled posts queue from database"""
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).all()
                
                result = []
                for post in posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'drive_file_id': post.drive_file_id,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'status': post.status,
                        'created_at': post.created_at.isoformat(),
                        'posted_at': post.posted_at.isoformat() if post.posted_at else None,
                        'processing_started_at': post.processing_started_at.isoformat() if post.processing_started_at else None,
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error loading queue from database: {e}")
            return []
    
    def _save_queue(self):
        """No-op: Database saves are handled per operation with transactions"""
        pass
    
    def _generate_schedule_times_from_start(self, num_posts: int, start_time: datetime) -> List[datetime]:
        """Generate randomized schedule times starting from a specific time
        
        Args:
            num_posts: Number of posts to schedule
            start_time: Starting datetime (must be timezone-aware)
        
        Returns:
            List of datetime objects in NY timezone
        """
        if num_posts == 0:
            return []
        
        schedule_times = []
        
        end_of_day = start_time.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        
        time_until_end = (end_of_day - start_time).total_seconds() / 3600
        
        if num_posts == 1:
            schedule_times.append(start_time)
        else:
            hours_between = time_until_end / num_posts
            
            for i in range(num_posts):
                if i == 0:
                    scheduled_time = start_time
                else:
                    base_time = start_time + timedelta(hours=hours_between * i)
                    
                    max_jitter_minutes = int(hours_between * 60 * 0.5)
                    random_minutes = random.randint(0, max_jitter_minutes)
                    random_seconds = random.randint(0, 59)
                    
                    scheduled_time = base_time + timedelta(minutes=random_minutes, seconds=random_seconds)
                
                if scheduled_time < end_of_day:
                    schedule_times.append(scheduled_time)
        
        return schedule_times
    
    def _get_first_slot_time(self) -> datetime:
        """Get the first scheduling slot based on current NY time
        
        Returns:
            Datetime for first slot (30-60 min from now if past 9am, otherwise 9am today)
        """
        now_ny = datetime.now(self.ny_tz)
        
        if 9 <= now_ny.hour < 24:
            minutes_delay = random.randint(30, 60)
            first_slot = now_ny + timedelta(minutes=minutes_delay)
            
            cutoff_midnight = now_ny.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            
            if first_slot >= cutoff_midnight:
                first_slot = now_ny.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
            
            return first_slot
        else:
            return now_ny.replace(hour=9, minute=0, second=0, microsecond=0)
    
    def is_file_already_scheduled_or_posted(self, drive_file_id: str, username: str = None, platforms: List[str] = None) -> Dict:
        """Check if a file ID is already in the queue OR posting history for THIS ACCOUNT
        
        This is the MASTER duplicate prevention check. It checks:
        1. Current queue (pending, posted, processing) FOR THIS ACCOUNT
        2. Posting history (previously uploaded videos) FOR THIS ACCOUNT
        
        CRITICAL: Different accounts CAN post the same video - we only check within the same account!
        
        Args:
            drive_file_id: Google Drive file ID to check
            username: Account username to check (REQUIRED for proper filtering)
            platforms: Optional list of platforms to check (if None, checks any platforms)
            
        Returns:
            Dict with:
            - 'exists': bool - True if file exists in queue/history FOR THIS ACCOUNT
            - 'username': str - Account that has the file (if exists)
            - 'status': str - Current status (if exists)
            - 'is_conflict': bool - Always False now (removed cross-account blocking)
        """
        try:
            with SessionLocal() as session:
                # CRITICAL FIX: Filter by BOTH drive_file_id AND username (same account only)
                query = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.drive_file_id == drive_file_id,
                    ScheduledPost.status.in_(['pending', 'posted', 'processing'])
                )
                
                # Only check within the SAME account
                if username:
                    query = query.filter(Account.username == username)
                else:
                    self.logger.warning(f"Duplicate check called WITHOUT username for file {drive_file_id}")
                
                scheduled_post = query.first()
                
                if scheduled_post:
                    self.logger.info(f"Found scheduled post: file={drive_file_id}, account={scheduled_post.account.username}, status={scheduled_post.status}, platforms={scheduled_post.platforms}")
                
                if scheduled_post:
                    is_conflict = username and scheduled_post.account.username != username
                    
                    if platforms:
                        post_platforms = scheduled_post.platforms or []
                        platform_overlap = any(p in post_platforms for p in platforms)
                        if not platform_overlap:
                            pass
                        else:
                            return {
                                'exists': True,
                                'username': scheduled_post.account.username,
                                'status': scheduled_post.status,
                                'is_conflict': is_conflict,
                                'message': f"File {drive_file_id} already {scheduled_post.status} for {scheduled_post.account.username} on platforms: {', '.join(scheduled_post.platforms or [])}"
                            }
                    else:
                        return {
                            'exists': True,
                            'username': scheduled_post.account.username,
                            'status': scheduled_post.status,
                            'is_conflict': is_conflict,
                            'message': f"File {drive_file_id} already {scheduled_post.status} for {scheduled_post.account.username} on platforms: {', '.join(scheduled_post.platforms or [])}"
                        }
                
                # CRITICAL FIX: Also filter posting history by username (same account only)
                history_query = session.query(PostingHistory).join(Account).filter(
                    PostingHistory.drive_file_id == drive_file_id
                )
                
                # Only check within the SAME account
                if username:
                    history_query = history_query.filter(Account.username == username)
                
                history_entry = history_query.first()
                
                if history_entry:
                    is_conflict = False  # No cross-account conflicts anymore
                    
                    if platforms:
                        hist_platforms = history_entry.platforms or []
                        platform_overlap = any(p in hist_platforms for p in platforms)
                        if not platform_overlap:
                            pass
                        else:
                            return {
                                'exists': True,
                                'username': history_entry.account.username,
                                'status': 'posted',
                                'is_conflict': is_conflict,
                                'message': f"File {drive_file_id} already posted for {history_entry.account.username} on platforms: {', '.join(history_entry.platforms or [])}"
                            }
                    else:
                        return {
                            'exists': True,
                            'username': history_entry.account.username,
                            'status': 'posted',
                            'is_conflict': is_conflict,
                            'message': f"File {drive_file_id} already posted for {history_entry.account.username} on platforms: {', '.join(history_entry.platforms or [])}"
                        }
                
                return {'exists': False, 'is_conflict': False}
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error checking file status in database: {e}")
            return {'exists': False, 'is_conflict': False}
    
    def is_file_assigned_to_account(self, drive_file_id: str, username: str) -> bool:
        """Check if a file is already assigned to a specific account
        
        This prevents the same video from being posted to multiple accounts
        
        Args:
            drive_file_id: Google Drive file ID
            username: Account username
            
        Returns:
            True if file is assigned to this account, False otherwise
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.drive_file_id == drive_file_id
                ).first()
                
                if post:
                    if post.account.username == username:
                        return True
                    else:
                        self.logger.warning(f"File {drive_file_id} already assigned to {post.account.username}, cannot assign to {username}")
                        return False
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error checking file assignment: {e}")
            return False
    
    def get_file_assignment(self, drive_file_id: str) -> Optional[Dict]:
        """Get the account assignment for a file
        
        Args:
            drive_file_id: Google Drive file ID
            
        Returns:
            Dict with username and status if file is assigned, None otherwise
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.drive_file_id == drive_file_id
                ).first()
                
                if post:
                    return {
                        'username': post.account.username,
                        'status': post.status,
                        'filename': post.filename
                    }
                return None
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting file assignment: {e}")
            return None
    
    def schedule_posts(self, username: str, drive_file_ids: List[str], filenames: List[str], remaining_kpi: Optional[int] = None, platforms: Optional[List[str]] = None) -> List[Dict]:
        """Schedule multiple posts with randomized times
        
        Args:
            username: Account username
            drive_file_ids: List of Google Drive file IDs
            filenames: List of filenames
            remaining_kpi: Optional remaining KPI slots for today (if None, schedules all for today)
            platforms: Optional list of platforms to post to (if None, uses account's default platforms)
        
        Returns:
            List of scheduled post objects
        """
        num_posts = len(drive_file_ids)
        
        account_manager = AccountManager()
        account = account_manager.get_account(username)
        
        if platforms is None:
            selected_platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads']) if account else ['tiktok', 'youtube', 'instagram', 'x', 'threads']
        else:
            selected_platforms = platforms
        
        try:
            with SessionLocal() as session:
                db_account = session.query(Account).filter(Account.username == username).first()
                if not db_account:
                    self.logger.error(f"Account {username} not found in database")
                    return []
                
                existing_posts = session.query(ScheduledPost).filter(
                    ScheduledPost.account_id == db_account.id,
                    ScheduledPost.status == 'pending'
                ).all()
                
                if existing_posts:
                    latest_time = max(post.scheduled_at for post in existing_posts)
                    buffer_minutes = random.randint(30, 60)
                    first_slot = latest_time + timedelta(minutes=buffer_minutes)
                    self.logger.info(f"Continuing schedule from last post at {latest_time.strftime('%I:%M %p')} + {buffer_minutes} min")
                else:
                    first_slot = self._get_first_slot_time()
                
                kpi_limit = account.get('kpi_limit') if account else None
                
                first_slot_date = first_slot.date()
                now_date = datetime.now(self.ny_tz).date()
                
                if first_slot_date == now_date and remaining_kpi is not None:
                    posts_for_today = min(num_posts, remaining_kpi)
                elif kpi_limit:
                    day_start = first_slot.replace(hour=0, minute=0, second=0, microsecond=0)
                    day_end = day_start + timedelta(days=1)
                    
                    already_scheduled_this_day = session.query(ScheduledPost).filter(
                        ScheduledPost.account_id == db_account.id,
                        ScheduledPost.status == 'pending',
                        ScheduledPost.scheduled_at >= day_start,
                        ScheduledPost.scheduled_at < day_end
                    ).count()
                    
                    available_slots = max(kpi_limit - already_scheduled_this_day, 0)
                    posts_for_today = min(num_posts, available_slots)
                    self.logger.info(f"Day {first_slot_date} has {already_scheduled_this_day} posts, {available_slots} slots available")
                else:
                    posts_for_today = num_posts
                
                if posts_for_today > 0:
                    today_times = self._generate_schedule_times_from_start(posts_for_today, first_slot)
                    all_times = today_times
                else:
                    today_times = []
                    all_times = []
                
                remaining_posts = num_posts - posts_for_today
                if remaining_posts > 0 and kpi_limit is not None and kpi_limit > 0:
                    next_day_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    
                    current_day = next_day_9am
                    posts_scheduled = 0
                    
                    while posts_scheduled < remaining_posts:
                        posts_for_this_day = min(kpi_limit, remaining_posts - posts_scheduled)
                        day_times = self._generate_schedule_times_from_start(posts_for_this_day, current_day)
                        all_times.extend(day_times)
                        posts_scheduled += posts_for_this_day
                        
                        self.logger.info(f"Scheduled {posts_for_this_day} posts for {current_day.strftime('%b %d')}")
                        current_day += timedelta(days=1)
                elif remaining_posts > 0:
                    tomorrow_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    tomorrow_times = self._generate_schedule_times_from_start(remaining_posts, tomorrow_9am)
                    all_times.extend(tomorrow_times)
                
                filtered_files = []
                filtered_filenames = []
                skipped_count = 0
                
                for file_id, filename in zip(drive_file_ids, filenames):
                    self.logger.info(f"🔍 CHECKING: file_id={file_id}, filename={filename}, requesting_user={username}, platforms={selected_platforms}")
                    assignment_check = self.is_file_already_scheduled_or_posted(file_id, username, selected_platforms)
                    
                    self.logger.info(f"✅ RESULT: {filename}: exists={assignment_check['exists']}, found_username={assignment_check.get('username', 'N/A')}, status={assignment_check.get('status', 'N/A')}, is_conflict={assignment_check.get('is_conflict', False)}")
                    
                    if assignment_check['exists']:
                        if assignment_check['is_conflict']:
                            self.logger.error(
                                f"CONFLICT: File {filename} already assigned to {assignment_check['username']}, "
                                f"cannot schedule for {username}"
                            )
                            skipped_count += 1
                        else:
                            self.logger.warning(f"Skipping duplicate file already in queue for {username}: {filename}")
                            skipped_count += 1
                    else:
                        filtered_files.append(file_id)
                        filtered_filenames.append(filename)
                
                if skipped_count > 0:
                    self.logger.info(f"Skipped {skipped_count} duplicate file(s) for {username}")
                
                if not filtered_files:
                    self.logger.warning(f"All {len(drive_file_ids)} file(s) are already scheduled/posted for {username}")
                    return []
                
                drive_file_ids = filtered_files
                filenames = filtered_filenames
                num_posts = len(drive_file_ids)
                
                if num_posts != len(all_times):
                    if posts_for_today > 0:
                        posts_for_today = min(num_posts, posts_for_today)
                        today_times = self._generate_schedule_times_from_start(posts_for_today, first_slot)
                        all_times = today_times
                    else:
                        today_times = []
                        all_times = []
                    
                    remaining_posts = num_posts - posts_for_today
                    if remaining_posts > 0 and kpi_limit is not None and kpi_limit > 0:
                        next_day_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                        current_day = next_day_9am
                        posts_scheduled = 0
                        
                        while posts_scheduled < remaining_posts:
                            posts_for_this_day = min(kpi_limit, remaining_posts - posts_scheduled)
                            day_times = self._generate_schedule_times_from_start(posts_for_this_day, current_day)
                            all_times.extend(day_times)
                            posts_scheduled += posts_for_this_day
                            current_day += timedelta(days=1)
                    elif remaining_posts > 0:
                        tomorrow_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                        tomorrow_times = self._generate_schedule_times_from_start(remaining_posts, tomorrow_9am)
                        all_times.extend(tomorrow_times)
                
                scheduled_posts = []
                
                for i, (file_id, filename) in enumerate(zip(drive_file_ids, filenames)):
                    if i >= len(all_times):
                        self.logger.warning(f"Not enough time slots generated for all posts")
                        break
                    
                    scheduled_time = all_times[i]
                    
                    time_collision = session.query(ScheduledPost).filter(
                        ScheduledPost.account_id == db_account.id,
                        ScheduledPost.status == 'pending',
                        ScheduledPost.scheduled_at == scheduled_time
                    ).first()
                    
                    if time_collision:
                        self.logger.warning(
                            f"⚠️ Time slot collision detected: {username} already has post at {scheduled_time.strftime('%I:%M %p %Z')}"
                        )
                        self.logger.info(f"Skipping {filename} due to time collision, will use next available slot")
                        continue
                    
                    today_cutoff = first_slot.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    if scheduled_time < today_cutoff:
                        scheduled_for_day = 'today'
                    else:
                        days_from_now = (scheduled_time.date() - datetime.now(self.ny_tz).date()).days
                        scheduled_for_day = f'day_{days_from_now}' if days_from_now > 1 else 'tomorrow'
                    
                    new_post = ScheduledPost(
                        account_id=db_account.id,
                        drive_file_id=file_id,
                        filename=filename,
                        scheduled_at=scheduled_time,
                        status='pending',
                        platforms=selected_platforms,
                        post_metadata={'scheduled_for_day': scheduled_for_day}
                    )
                    
                    session.add(new_post)
                    session.flush()
                    
                    post_dict = {
                        'id': str(new_post.id),
                        'username': username,
                        'drive_file_id': file_id,
                        'filename': filename,
                        'scheduled_at': scheduled_time.isoformat(),
                        'status': 'pending',
                        'created_at': datetime.now(self.ny_tz).isoformat(),
                        'posted_at': None,
                        'scheduled_for_day': scheduled_for_day,
                        'platforms': selected_platforms
                    }
                    
                    scheduled_posts.append(post_dict)
                    
                    day_label = "today" if i < posts_for_today else scheduled_time.strftime('%b %d')
                    self.logger.info(f"Scheduled post for {username} ({day_label}): {filename} at {scheduled_time.strftime('%I:%M %p %Z')}")
                
                session.commit()
                return scheduled_posts
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error scheduling posts in database: {e}")
            return []
    
    def get_pending_posts(self) -> List[Dict]:
        """Get all pending scheduled posts"""
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.status == 'pending'
                ).all()
                
                result = []
                for post in posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'drive_file_id': post.drive_file_id,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'status': post.status,
                        'created_at': post.created_at.isoformat(),
                        'posted_at': post.posted_at.isoformat() if post.posted_at else None,
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting pending posts: {e}")
            return []
    
    def get_pending_by_username(self, username: str) -> List[Dict]:
        """Get pending scheduled posts for a specific username"""
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.status == 'pending',
                    Account.username == username
                ).all()
                
                result = []
                for post in posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'drive_file_id': post.drive_file_id,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'status': post.status,
                        'created_at': post.created_at.isoformat(),
                        'posted_at': post.posted_at.isoformat() if post.posted_at else None,
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting pending posts for {username}: {e}")
            return []
    
    def get_due_posts(self) -> List[Dict]:
        """Get posts that are due to be posted now"""
        now_ny = datetime.now(self.ny_tz)
        
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.status == 'pending',
                    ScheduledPost.scheduled_at <= now_ny
                ).all()
                
                result = []
                for post in posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'drive_file_id': post.drive_file_id,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'status': post.status,
                        'created_at': post.created_at.isoformat(),
                        'posted_at': post.posted_at.isoformat() if post.posted_at else None,
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting due posts: {e}")
            return []
    
    def mark_as_processing(self, post_id: str):
        """Mark a scheduled post as currently being processed
        
        This prevents race conditions where multiple scheduler iterations
        pick up the same post if processing takes longer than the loop interval.
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    post.status = 'processing'
                    post.processing_started_at = datetime.now(self.ny_tz)
                    session.commit()
                    self.logger.info(f"Marked post {post_id} as processing")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error marking post as processing: {e}")
            return False
    
    def reset_stuck_processing_posts(self, timeout_minutes: int = 5) -> int:
        """Reset posts that have been stuck in processing status for too long
        
        Args:
            timeout_minutes: Number of minutes after which a processing post is considered stuck
            
        Returns:
            Number of posts that were reset
        """
        try:
            with SessionLocal() as session:
                now_ny = datetime.now(self.ny_tz)
                cutoff_time = now_ny - timedelta(minutes=timeout_minutes)
                
                stuck_posts = session.query(ScheduledPost).filter(
                    ScheduledPost.status == 'processing',
                    ScheduledPost.processing_started_at < cutoff_time
                ).all()
                
                count = 0
                for post in stuck_posts:
                    post.status = 'pending'
                    post.processing_started_at = None
                    count += 1
                    self.logger.warning(f"Reset stuck processing post: {post.filename} (was processing for > {timeout_minutes} min)")
                
                if count > 0:
                    session.commit()
                
                return count
        except SQLAlchemyError as e:
            self.logger.error(f"Error resetting stuck processing posts: {e}")
            return 0
    
    def get_user_scheduled_posts(self, username: str) -> List[Dict]:
        """Get scheduled posts for a specific user"""
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).filter(
                    Account.username == username,
                    ScheduledPost.status == 'pending'
                ).all()
                
                result = []
                for post in posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'drive_file_id': post.drive_file_id,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'status': post.status,
                        'created_at': post.created_at.isoformat(),
                        'posted_at': post.posted_at.isoformat() if post.posted_at else None,
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting scheduled posts for {username}: {e}")
            return []
    
    def count_scheduled_posts_today(self, username: str) -> int:
        """Count how many posts are already scheduled for today for this user
        
        This is CRITICAL for KPI enforcement - we need to count pending scheduled posts
        to avoid bunching when the daily limit is reached
        """
        now_ny = datetime.now(self.ny_tz)
        today_start = now_ny.replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow_start = today_start + timedelta(days=1)
        
        try:
            with SessionLocal() as session:
                count = session.query(ScheduledPost).join(Account).filter(
                    Account.username == username,
                    ScheduledPost.status == 'pending',
                    ScheduledPost.scheduled_at >= today_start,
                    ScheduledPost.scheduled_at < tomorrow_start
                ).count()
                
                return count
        except SQLAlchemyError as e:
            self.logger.error(f"Error counting scheduled posts for today: {e}")
            return 0
    
    def count_posts_for_username(self, username: str) -> int:
        """Count total scheduled posts for a username
        
        Used to verify database saves after scheduling operations
        """
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                if not account:
                    return 0
                return session.query(ScheduledPost).filter(
                    ScheduledPost.account_id == account.id,
                    ScheduledPost.status == 'pending'
                ).count()
        except Exception as e:
            self.logger.error(f"Error counting posts: {e}")
            return 0
    
    def update_post_status(self, post_id: str, status: str, posted_at: Optional[datetime] = None):
        """Update the status of a scheduled post"""
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    post.status = status
                    if posted_at:
                        post.posted_at = posted_at
                    session.commit()
                    self.logger.info(f"Updated post {post_id} status to {status}")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error updating post status: {e}")
            return False
    
    def remove_post(self, post_id: str):
        """Remove a scheduled post from the queue"""
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    session.delete(post)
                    session.commit()
                    self.logger.info(f"Removed post {post_id} from queue")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error removing post: {e}")
            return False
    
    def clear_queue(self, username: Optional[str] = None):
        """Clear all pending posts (optionally for specific user)"""
        try:
            with SessionLocal() as session:
                if username:
                    posts = session.query(ScheduledPost).join(Account).filter(
                        Account.username == username,
                        ScheduledPost.status == 'pending'
                    ).all()
                else:
                    posts = session.query(ScheduledPost).filter(
                        ScheduledPost.status == 'pending'
                    ).all()
                
                count = len(posts)
                for post in posts:
                    session.delete(post)
                
                session.commit()
                
                if username:
                    self.logger.info(f"Cleared {count} pending posts for {username}")
                else:
                    self.logger.info(f"Cleared all {count} pending posts")
                
                return count
        except SQLAlchemyError as e:
            self.logger.error(f"Error clearing queue: {e}")
            return 0
    
    def get_queue_stats(self) -> Dict:
        """Get statistics about the queue"""
        try:
            with SessionLocal() as session:
                total = session.query(ScheduledPost).count()
                pending = session.query(ScheduledPost).filter(ScheduledPost.status == 'pending').count()
                processing = session.query(ScheduledPost).filter(ScheduledPost.status == 'processing').count()
                posted = session.query(ScheduledPost).filter(ScheduledPost.status == 'posted').count()
                failed = session.query(ScheduledPost).filter(ScheduledPost.status == 'failed').count()
                
                return {
                    'total': total,
                    'pending': pending,
                    'processing': processing,
                    'posted': posted,
                    'failed': failed
                }
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting queue stats: {e}")
            return {
                'total': 0,
                'pending': 0,
                'processing': 0,
                'posted': 0,
                'failed': 0
            }

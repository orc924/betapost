"""
Scheduling Queue
Manages scheduled video posts with randomized time slots
"""

import os
import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta, timezone
import pytz
import random
import uuid as uuid_lib
from account_manager import AccountManager
from database import SessionLocal, ScheduledPost, PostingHistory, Account
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import text


class SchedulingQueue:
    """Manages queue of scheduled video posts"""
    
    def __init__(self, queue_file: str = "logs/scheduled_posts.json"):
        self.logger = logging.getLogger('SchedulingQueue')
        # Use NY timezone for internal scheduling calculations (prevents clustering)
        # Bangkok timezone is only for DISPLAY to user
        self.ny_tz = pytz.timezone('America/New_York')
        self.display_tz = pytz.timezone('Asia/Bangkok')
    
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
    
    def check_duplicate(self, username: str, drive_file_id: str) -> Optional[Dict]:
        """Check if a video is already scheduled for this user
        
        Args:
            username: Account username
            drive_file_id: Google Drive file ID
            
        Returns:
            Dict with scheduled_at if duplicate found, None otherwise
        """
        try:
            with SessionLocal() as session:
                # Find the account
                account = session.query(Account).filter(Account.username == username).first()
                if not account:
                    return None
                
                # Check for existing scheduled or pending posts with this file ID
                existing = session.query(ScheduledPost).filter(
                    ScheduledPost.account_id == account.id,
                    ScheduledPost.drive_file_id == drive_file_id,
                    ScheduledPost.status.in_(['pending', 'processing'])
                ).first()
                
                if existing:
                    scheduled_time = existing.scheduled_at
                    # Format time in Bangkok timezone for display
                    bangkok_time = scheduled_time.astimezone(self.display_tz)
                    return {
                        'scheduled_at': bangkok_time.strftime('%Y-%m-%d %I:%M %p Bangkok'),
                        'id': str(existing.id),
                        'status': existing.status
                    }
                
                return None
        except SQLAlchemyError as e:
            self.logger.error(f"Error checking duplicate: {e}")
            return None
    
    def update_post_platforms(self, username: str, drive_file_id: str, new_platforms: List[str]) -> bool:
        """Update the platforms of an existing pending scheduled post
        
        Args:
            username: Account username
            drive_file_id: Google Drive file ID
            new_platforms: New list of platforms to schedule to
            
        Returns:
            True if updated successfully, False otherwise
        """
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                if not account:
                    self.logger.error(f"Account {username} not found for platform update")
                    return False
                
                existing = session.query(ScheduledPost).filter(
                    ScheduledPost.account_id == account.id,
                    ScheduledPost.drive_file_id == drive_file_id,
                    ScheduledPost.status == 'pending'
                ).first()
                
                if existing:
                    old_platforms = existing.platforms
                    existing.platforms = new_platforms
                    session.commit()
                    self.logger.info(f"✅ Updated platforms for {drive_file_id}: {old_platforms} -> {new_platforms}")
                    return True
                else:
                    self.logger.warning(f"No pending post found for {drive_file_id} to update")
                    return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error updating post platforms: {e}")
            return False
    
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
    
    def _get_all_occupied_slots(self, session, exclude_account_id: Optional[int] = None) -> List[Dict]:
        """Get all occupied time slots across ALL accounts (for global collision detection)
        
        Args:
            session: Database session
            exclude_account_id: Optional account ID to exclude from results
        
        Returns:
            List of dicts with 'username', 'scheduled_at', 'account_id'
        """
        query = session.query(ScheduledPost, Account).join(Account).filter(
            ScheduledPost.status == 'pending'
        )
        
        if exclude_account_id:
            query = query.filter(ScheduledPost.account_id != exclude_account_id)
        
        posts = query.all()
        
        occupied_slots = []
        for post, account in posts:
            occupied_slots.append({
                'username': account.username,
                'scheduled_at': post.scheduled_at,
                'account_id': post.account_id
            })
        
        occupied_slots.sort(key=lambda x: x['scheduled_at'])
        return occupied_slots
    
    def _check_global_time_collision(self, proposed_time: datetime, occupied_slots: List[Dict], 
                                      min_gap_minutes: int = 5) -> Optional[Dict]:
        """Check if proposed time conflicts with any existing post (within min_gap_minutes)
        
        Args:
            proposed_time: Time to check for collisions
            occupied_slots: List of occupied time slots from _get_all_occupied_slots()
            min_gap_minutes: Minimum gap required between posts (default 5 minutes)
        
        Returns:
            Dict with collision info if conflict found, None otherwise
        """
        for slot in occupied_slots:
            time_diff = abs((proposed_time - slot['scheduled_at']).total_seconds() / 60)
            
            if time_diff < min_gap_minutes:
                return {
                    'conflict_with': slot['username'],
                    'conflict_time': slot['scheduled_at'],
                    'gap_minutes': time_diff
                }
        
        return None
    
    def _find_next_available_slot(self, initial_time: datetime, occupied_slots: List[Dict], 
                                   min_gap_minutes: int = 5, max_attempts: int = 50) -> datetime:
        """Find next available time slot that doesn't conflict with any existing posts
        
        Args:
            initial_time: Starting time to search from
            occupied_slots: List of occupied time slots
            min_gap_minutes: Minimum gap required between posts (default 5 minutes)
            max_attempts: Maximum number of attempts to find a slot
        
        Returns:
            Safe datetime that doesn't conflict with any existing posts
        """
        proposed_time = initial_time
        
        for attempt in range(max_attempts):
            collision = self._check_global_time_collision(proposed_time, occupied_slots, min_gap_minutes)
            
            if not collision:
                if attempt > 0:
                    self.logger.info(
                        f"✅ Found safe slot after {attempt} attempts: "
                        f"{proposed_time.strftime('%I:%M %p')} (moved {int((proposed_time - initial_time).total_seconds() / 60)} min from original)"
                    )
                return proposed_time
            
            advance_minutes = random.randint(5, 15)
            proposed_time = proposed_time + timedelta(minutes=advance_minutes)
            
            self.logger.debug(
                f"⚠️ Collision detected with {collision['conflict_with']} at "
                f"{collision['conflict_time'].strftime('%I:%M %p')} (gap: {collision['gap_minutes']:.1f} min). "
                f"Advancing {advance_minutes} min..."
            )
        
        self.logger.warning(
            f"⚠️ Failed to find collision-free slot after {max_attempts} attempts. "
            f"Rolling to next day at 9:00 AM to guarantee safety."
        )
        
        next_day_9am = proposed_time.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
        proposed_time = next_day_9am
        
        while True:
            collision = self._check_global_time_collision(proposed_time, occupied_slots, min_gap_minutes)
            
            if not collision:
                self.logger.warning(
                    f"✅ Found safe slot on next day: {proposed_time.strftime('%b %d, %I:%M %p')} "
                    f"(posts spilled to next day due to schedule congestion)"
                )
                return proposed_time
            
            proposed_time = proposed_time + timedelta(minutes=5)
            
            self.logger.debug(
                f"⚠️ Next-day collision with {collision['conflict_with']} at "
                f"{collision['conflict_time'].strftime('%I:%M %p')}. Advancing 5 min..."
            )
    
    def is_file_already_scheduled_or_posted(self, drive_file_id: str, username: str = None, platforms: List[str] = None, filename: str = None) -> Dict:
        """Check if a file ID is already in the queue OR posting history for THIS ACCOUNT ONLY
        
        This is the MASTER duplicate prevention check. It checks:
        1. Current queue (pending, posted, processing) FOR THIS ACCOUNT ONLY
        2. Posting history (previously uploaded videos) FOR THIS ACCOUNT ONLY
        
        CRITICAL: Different accounts CAN post the same video - we only check within the same account!
        
        Args:
            drive_file_id: Google Drive file ID to check
            username: Account username to check (REQUIRED for proper filtering)
            platforms: Optional list of platforms to check (if None, checks any platforms)
            
        Returns:
            Dict with:
            - 'exists': bool - True if file exists in queue/history FOR THIS ACCOUNT ONLY
            - 'username': str - Account that has the file (if exists)
            - 'status': str - Current status (if exists)
            - 'is_conflict': bool - Always False (no cross-account blocking)
        """
        if not username:
            self.logger.error(f"🚨 CRITICAL: is_file_already_scheduled_or_posted called WITHOUT username for file {drive_file_id}")
            return {'exists': False, 'is_conflict': False}
        
        try:
            with SessionLocal() as session:
                # CRITICAL: ONLY query for THIS account - ignore all other accounts
                scheduled_post = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.drive_file_id == drive_file_id,
                    ScheduledPost.status.in_(['pending', 'posted', 'processing']),
                    Account.username == username  # MUST filter by username - ignore other accounts!
                ).first()
                
                if scheduled_post:
                    self.logger.info(f"✅ Found SAME-ACCOUNT duplicate: file={drive_file_id}, account={username}, status={scheduled_post.status}")
                    
                    if platforms:
                        post_platforms = scheduled_post.platforms or []
                        platform_overlap = any(p in post_platforms for p in platforms)
                        if not platform_overlap:
                            # Different platforms - allow it
                            pass
                        else:
                            return {
                                'exists': True,
                                'username': username,
                                'status': scheduled_post.status,
                                'is_conflict': False,
                                'message': f"File already {scheduled_post.status} for {username} on overlapping platforms"
                            }
                    else:
                        return {
                            'exists': True,
                            'username': username,
                            'status': scheduled_post.status,
                            'is_conflict': False,
                            'message': f"File already {scheduled_post.status} for {username}"
                        }
                
                # Also check posting history - ONLY for THIS account
                history_entry = session.query(PostingHistory).join(Account).filter(
                    PostingHistory.drive_file_id == drive_file_id,
                    Account.username == username  # MUST filter by username - ignore other accounts!
                ).first()
                
                if history_entry:
                    self.logger.info(f"✅ Found SAME-ACCOUNT history: file={drive_file_id}, account={username}, was posted before")
                    
                    if platforms:
                        hist_platforms = history_entry.platforms or []
                        platform_overlap = any(p in hist_platforms for p in platforms)
                        if not platform_overlap:
                            # Different platforms - allow it
                            pass
                        else:
                            return {
                                'exists': True,
                                'username': username,
                                'status': 'posted',
                                'is_conflict': False,
                                'message': f"File already posted for {username} on overlapping platforms"
                            }
                    else:
                        return {
                            'exists': True,
                            'username': username,
                            'status': 'posted',
                            'is_conflict': False,
                            'message': f"File already posted for {username}"
                        }
                
                if filename:
                    filename_in_queue = session.query(ScheduledPost).join(Account).filter(
                        ScheduledPost.filename == filename,
                        ScheduledPost.status.in_(['pending', 'posted', 'processing']),
                        Account.username == username
                    ).first()
                    
                    if filename_in_queue:
                        self.logger.info(f"✅ Found duplicate by FILENAME: {filename} for {username}")
                        
                        if platforms:
                            post_platforms = filename_in_queue.platforms or []
                            platform_overlap = any(p in post_platforms for p in platforms)
                            if not platform_overlap:
                                pass
                            else:
                                return {
                                    'exists': True,
                                    'username': username,
                                    'status': filename_in_queue.status,
                                    'is_conflict': False,
                                    'message': f'Same filename already {filename_in_queue.status} for {username} on overlapping platforms'
                                }
                        else:
                            return {
                                'exists': True,
                                'username': username,
                                'status': filename_in_queue.status,
                                'is_conflict': False,
                                'message': f'Same filename already {filename_in_queue.status} for {username}'
                            }
                    
                    filename_in_history = session.query(PostingHistory).join(Account).filter(
                        PostingHistory.video_filename == filename,
                        Account.username == username
                    ).first()
                    
                    if filename_in_history:
                        self.logger.info(f"✅ Found duplicate by FILENAME in history: {filename} for {username}")
                        
                        if platforms:
                            hist_platforms = filename_in_history.platforms or []
                            platform_overlap = any(p in hist_platforms for p in platforms)
                            if not platform_overlap:
                                pass
                            else:
                                return {
                                    'exists': True,
                                    'username': username,
                                    'status': 'posted',
                                    'is_conflict': False,
                                    'message': f'Same filename already posted for {username} on overlapping platforms'
                                }
                        else:
                            return {
                                'exists': True,
                                'username': username,
                                'status': 'posted',
                                'is_conflict': False,
                                'message': f'Same filename already posted for {username}'
                            }
                
                self.logger.info(f"✅ NO duplicate for {username}: file={drive_file_id} is ELIGIBLE")
                return {'exists': False, 'is_conflict': False}
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error checking file status in database: {e}")
            return {'exists': False, 'is_conflict': False}
    
    
    
    def get_file_assignment(self, drive_file_id: str) -> Optional[Dict]:
        """Get the account assignment for a file (INFO ONLY - does NOT block cross-account)
        
        IMPORTANT: Multiple accounts CAN post the same video - this is for info only!
        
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
        self.logger.info(f"📥 schedule_posts CALLED: username={username}, num_files={num_posts}, platforms={platforms}")
        
        account_manager = AccountManager()
        account = account_manager.get_account(username)
        
        if platforms is None:
            selected_platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads']) if account else ['tiktok', 'youtube', 'instagram', 'x', 'threads']
        else:
            selected_platforms = platforms
        
        available_platforms = []
        platform_skip_reasons = {}
        
        for platform in selected_platforms:
            can_post, skip_reason = account_manager.can_post_to_platform(username, platform)
            if can_post:
                available_platforms.append(platform)
            else:
                platform_skip_reasons[platform] = skip_reason
                self.logger.warning(f"⚠️ {skip_reason} for {username}")
        
        if not available_platforms:
            self.logger.error(f"❌ No platforms available for {username} - all limits reached")
            return []
        
        selected_platforms = available_platforms
        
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
                
                self.logger.info(f"🔍 STARTING DUPLICATE CHECK: Checking {len(drive_file_ids)} files for {username}")
                
                for file_id, filename in zip(drive_file_ids, filenames):
                    self.logger.info(f"🔍 CHECKING FILE: id={file_id}, name={filename}, user={username}, platforms={selected_platforms}")
                    assignment_check = self.is_file_already_scheduled_or_posted(file_id, username, selected_platforms, filename)
                    
                    self.logger.info(f"✅ DUPLICATE CHECK RESULT: {filename}: exists={assignment_check['exists']}, found_user={assignment_check.get('username', 'N/A')}, status={assignment_check.get('status', 'N/A')}, conflict={assignment_check.get('is_conflict', False)}")
                    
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
                
                occupied_slots = self._get_all_occupied_slots(session, exclude_account_id=db_account.id)
                self.logger.info(f"🔍 Global collision check: Found {len(occupied_slots)} occupied slots from other accounts")
                
                scheduled_posts = []
                
                for i, (file_id, filename) in enumerate(zip(drive_file_ids, filenames)):
                    if i >= len(all_times):
                        self.logger.warning(f"Not enough time slots generated for all posts")
                        break
                    
                    proposed_time = all_times[i]
                    
                    same_account_collision = session.query(ScheduledPost).filter(
                        ScheduledPost.account_id == db_account.id,
                        ScheduledPost.status == 'pending',
                        ScheduledPost.scheduled_at == proposed_time
                    ).first()
                    
                    if same_account_collision:
                        self.logger.warning(
                            f"⚠️ Same-account collision: {username} already has post at {proposed_time.strftime('%I:%M %p %Z')}"
                        )
                        self.logger.info(f"Skipping {filename} due to same-account collision")
                        continue
                    
                    global_collision = self._check_global_time_collision(proposed_time, occupied_slots, min_gap_minutes=5)
                    
                    if global_collision:
                        self.logger.info(
                            f"⚠️ Cross-account collision: {username}'s post at {proposed_time.strftime('%I:%M %p')} "
                            f"conflicts with {global_collision['conflict_with']} (gap: {global_collision['gap_minutes']:.1f} min)"
                        )
                        scheduled_time = self._find_next_available_slot(proposed_time, occupied_slots, min_gap_minutes=5)
                        self.logger.info(f"✅ Resolved: Moved {username}'s post to {scheduled_time.strftime('%I:%M %p')}")
                    else:
                        scheduled_time = proposed_time
                    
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
                    
                    occupied_slots.append({
                        'username': username,
                        'scheduled_at': scheduled_time,
                        'account_id': db_account.id
                    })
                    occupied_slots.sort(key=lambda x: x['scheduled_at'])
                    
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
                
                try:
                    session.commit()
                    self.logger.info(f"✅ Database commit successful for {len(scheduled_posts)} posts")
                    
                    # VERIFICATION: Re-query to confirm posts were saved
                    saved_count = session.query(ScheduledPost).filter(
                        ScheduledPost.account_id == db_account.id,
                        ScheduledPost.status == 'pending'
                    ).count()
                    self.logger.info(f"✅ Verification: {saved_count} pending posts now in database for {username}")
                    
                    return scheduled_posts
                except Exception as commit_error:
                    self.logger.error(f"❌ COMMIT FAILED: {commit_error}")
                    session.rollback()
                    return []
                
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
        """Get posts that are due to be posted now (all overdue posts + 10 min future window)"""
        now_utc = datetime.now(timezone.utc)
        window_end = now_utc + timedelta(minutes=10)
        
        try:
            with SessionLocal() as session:
                posts = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.status == 'pending',
                    ScheduledPost.scheduled_at <= window_end
                ).order_by(ScheduledPost.scheduled_at).all()
                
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
        
        ATOMIC WINNER-SELECTION: Uses a single atomic UPDATE query that only
        one worker can win, preventing race conditions and duplicate uploads.
        """
        try:
            with SessionLocal() as session:
                # ATOMIC UPDATE: Only one worker can successfully update from 'pending' to 'processing'
                # This guarantees exactly one winner even with concurrent workers
                result = session.execute(
                    text("""
                        UPDATE scheduled_posts 
                        SET status = 'processing', 
                            processing_started_at = :now
                        WHERE id = :post_id 
                        AND status = 'pending'
                        RETURNING id, drive_file_id, account_id, filename
                    """),
                    {'post_id': post_id, 'now': datetime.now(timezone.utc)}
                )
                session.commit()
                
                row = result.fetchone()
                if not row:
                    # Another worker already marked it or post doesn't exist
                    return False
                
                # We won! Check if this video was already posted (cleanup duplicate schedule entries)
                duplicate_in_history = session.query(PostingHistory).filter(
                    PostingHistory.drive_file_id == row.drive_file_id,
                    PostingHistory.account_id == row.account_id,
                    PostingHistory.success == True
                ).first()
                
                if duplicate_in_history:
                    # This video was already posted - delete the schedule entry
                    posted_date = duplicate_in_history.timestamp.strftime('%Y-%m-%d %I:%M %p')
                    self.logger.warning(
                        f"🚫 Duplicate detected: {row.filename} already posted on {posted_date}. Cancelling."
                    )
                    session.execute(
                        text("DELETE FROM scheduled_posts WHERE id = :post_id"),
                        {'post_id': post_id}
                    )
                    session.commit()
                    return False
                
                self.logger.info(f"Marked post {post_id} as processing")
                return True
        except SQLAlchemyError as e:
            self.logger.error(f"Error marking post as processing: {e}")
            return False
    
    def mark_as_posted(self, post_id: str):
        """Mark a scheduled post as successfully posted (all platforms succeeded)"""
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    post.status = 'posted'
                    post.posted_at = datetime.now(self.ny_tz)
                    session.commit()
                    self.logger.info(f"Marked post {post_id} as posted (all platforms successful)")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error marking post as posted: {e}")
            return False
    
    def mark_post_partial(self, post_id: str, successful_platforms: list, failed_platforms: list):
        """Mark a scheduled post as partially successful (some platforms succeeded, some failed)
        
        Args:
            post_id: UUID of the scheduled post
            successful_platforms: List of platforms that succeeded
            failed_platforms: List of platform dicts with 'platform' and 'error' keys
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    post.status = 'partial'
                    
                    failed_platform_names = [f['platform'] for f in failed_platforms] if isinstance(failed_platforms[0] if failed_platforms else None, dict) else failed_platforms
                    
                    metadata = post.post_metadata or {}
                    metadata['successful_platforms'] = successful_platforms
                    metadata['failed_platforms'] = failed_platform_names
                    post.post_metadata = metadata
                    
                    session.commit()
                    
                    success_str = ', '.join(successful_platforms) if successful_platforms else 'none'
                    failed_str = ', '.join(failed_platform_names) if failed_platform_names else 'none'
                    self.logger.warning(f"⚠️ Post {post_id} partially successful: {success_str} ✅, {failed_str} ❌")
                    
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error marking post as partial: {e}")
            return False
    
    def mark_as_failed(self, post_id: str, error_message: str = None):
        """Mark a scheduled post as failed"""
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    post.status = 'failed'
                    session.commit()
                    self.logger.error(f"Marked post {post_id} as failed: {error_message}")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error marking post as failed: {e}")
            return False
    
    def reschedule_for_retry(self, post_id: str, delay_minutes: int, reason: str = None):
        """
        Reschedule a post for retry after a delay.
        Used for download failures and other pre-upload errors.
        
        Args:
            post_id: The scheduled post UUID
            delay_minutes: Minutes to wait before retry
            reason: Optional reason for rescheduling
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    # Calculate new scheduled time
                    new_time = datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)
                    
                    # Reset to pending and update scheduled time
                    post.status = 'pending'
                    post.scheduled_at = new_time
                    post.processing_started_at = None
                    
                    session.commit()
                    self.logger.info(
                        f"Rescheduled post {post_id} for retry in {delay_minutes} min. "
                        f"Reason: {reason}"
                    )
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error rescheduling post for retry: {e}")
            return False
    
    def reset_stuck_processing_posts(self, timeout_minutes: int = 5) -> int:
        """Mark stuck processing posts as FAILED (prevents infinite retry loop)
        
        Args:
            timeout_minutes: Number of minutes after which a processing post is considered stuck
            
        Returns:
            Number of posts that were marked as failed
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
                    post.status = 'failed'
                    post.processing_started_at = None
                    count += 1
                    self.logger.warning(f"Marked stuck post as FAILED: {post.filename} (stuck for > {timeout_minutes} min)")
                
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
    
    def reset_account_completely(self, username: str) -> Dict:
        """COMPLETELY reset an account - clears ALL scheduled posts AND posting history
        
        This allows videos to be rescheduled from scratch.
        
        Args:
            username: Account to reset
            
        Returns:
            Dict with counts of deleted items
        """
        try:
            with SessionLocal() as session:
                # Find the account
                account = session.query(Account).filter(Account.username == username).first()
                if not account:
                    return {'scheduled_posts': 0, 'history_records': 0, 'error': f'Account {username} not found'}
                
                # Count and delete ALL scheduled posts (pending, posted, failed, everything)
                scheduled_posts = session.query(ScheduledPost).filter(
                    ScheduledPost.account_id == account.id
                ).all()
                scheduled_count = len(scheduled_posts)
                
                for post in scheduled_posts:
                    session.delete(post)
                
                # Count and delete ALL posting history
                history_records = session.query(PostingHistory).filter(
                    PostingHistory.account_id == account.id
                ).all()
                history_count = len(history_records)
                
                for record in history_records:
                    session.delete(record)
                
                session.commit()
                
                self.logger.info(f"🧹 COMPLETE RESET for {username}: Deleted {scheduled_count} scheduled posts + {history_count} history records")
                
                return {
                    'scheduled_posts': scheduled_count,
                    'history_records': history_count
                }
        except SQLAlchemyError as e:
            self.logger.error(f"Error resetting account {username}: {e}")
            return {'scheduled_posts': 0, 'history_records': 0, 'error': str(e)}
    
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
    
    def get_stuck_posts(self) -> List[Dict]:
        """Get posts that should have been processed but are still pending
        
        Returns:
            List of stuck posts (scheduled > 10 min ago, still pending)
        """
        try:
            with SessionLocal() as session:
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(minutes=10)
                
                stuck_posts = session.query(ScheduledPost).join(Account).filter(
                    ScheduledPost.status == 'pending',
                    ScheduledPost.scheduled_at < cutoff
                ).all()
                
                result = []
                for post in stuck_posts:
                    result.append({
                        'id': str(post.id),
                        'username': post.account.username,
                        'filename': post.filename,
                        'scheduled_at': post.scheduled_at.isoformat(),
                        'platforms': post.platforms or []
                    })
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting stuck posts: {e}")
            return []
    
    def reschedule_now(self, post_id: str) -> bool:
        """Reschedule a stuck post to process immediately
        
        Args:
            post_id: UUID of the post to reschedule
            
        Returns:
            True if successful, False otherwise
        """
        try:
            with SessionLocal() as session:
                post = session.query(ScheduledPost).filter(
                    ScheduledPost.id == post_id
                ).first()
                
                if post:
                    now = datetime.now(self.ny_tz)
                    post.scheduled_at = now
                    post.processing_started_at = None
                    session.commit()
                    self.logger.info(f"Rescheduled stuck post {post_id} to NOW")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error rescheduling post: {e}")
            return False

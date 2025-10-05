"""
Discord Bot Module V2
Multi-account support with instant and scheduled posting
"""

import os
import logging
import asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import View, Button
from typing import Dict, List, Optional
from datetime import datetime
import pytz

from google_drive_monitor import GoogleDriveMonitor
from ai_caption_generator import AICaptionGenerator
from safe_uploader import SafeMultiPlatformUploader
from account_manager import AccountManager
from scheduling_queue import SchedulingQueue


class ScheduleView(View):
    """View with button to see full schedule"""
    
    def __init__(self, posts: List[Dict], username: str, ny_tz, bangkok_tz):
        super().__init__(timeout=300)  # 5 minute timeout
        self.posts = sorted(posts, key=lambda p: p['scheduled_at'])
        self.username = username
        self.ny_tz = ny_tz
        self.bangkok_tz = bangkok_tz
        self.current_page = 0
        self.items_per_page = 15
    
    async def _show_page(self, interaction: discord.Interaction):
        """Show current page of schedule"""
        total_pages = (len(self.posts) + self.items_per_page - 1) // self.items_per_page
        start_idx = self.current_page * self.items_per_page
        end_idx = start_idx + self.items_per_page
        page_posts = self.posts[start_idx:end_idx]
        
        embed = discord.Embed(
            title=f"📅 Full Schedule: {self.username}",
            description=f"Page {self.current_page + 1}/{total_pages} • {len(self.posts)} total posts",
            color=discord.Color.blue()
        )
        
        for i, post in enumerate(page_posts, start_idx + 1):
            scheduled_time = datetime.fromisoformat(post['scheduled_at'])
            bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
            filename = post['filename'][:50]
            
            ny_str = scheduled_time.strftime('%I:%M %p (%b %d)')
            bangkok_str = bangkok_time.strftime('%I:%M %p (%b %d)')
            
            embed.add_field(
                name=f"#{i} {filename}",
                value=f"🇺🇸 {ny_str} • 🇹🇭 {bangkok_str}",
                inline=False
            )
        
        # Update view buttons based on page
        view = View(timeout=300)
        if self.current_page > 0:
            prev_button = Button(label="◀ Previous", style=discord.ButtonStyle.secondary)
            prev_button.callback = lambda i: self._previous_page(i)
            view.add_item(prev_button)
        
        if self.current_page < total_pages - 1:
            next_button = Button(label="Next ▶", style=discord.ButtonStyle.secondary)
            next_button.callback = lambda i: self._next_page(i)
            view.add_item(next_button)
        
        await interaction.response.edit_message(embed=embed, view=view)
    
    async def _previous_page(self, interaction: discord.Interaction):
        self.current_page -= 1
        await self._show_page(interaction)
    
    async def _next_page(self, interaction: discord.Interaction):
        self.current_page += 1
        await self._show_page(interaction)
    
    @discord.ui.button(label="View Full Schedule", style=discord.ButtonStyle.primary, emoji="📋")
    async def view_full_schedule(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Show full schedule paginated"""
        await self._show_page(interaction)


class AutoRepostBotV2(commands.Bot):
    """Multi-account Discord bot with scheduling"""
    
    def __init__(self, config: Dict):
        """Initialize the bot"""
        intents = discord.Intents.default()
        intents.message_content = True
        
        super().__init__(command_prefix='!', intents=intents)
        
        self.config = config
        self.drive_monitor = GoogleDriveMonitor(config)
        self.caption_generator = AICaptionGenerator(config)
        self.uploader = SafeMultiPlatformUploader(config)
        
        self.account_manager = AccountManager()
        self.scheduling_queue = SchedulingQueue()
        
        self.monitoring_active = False
        self.notification_channel = None
        self.allowed_channel_id = 1424354176884015104
        self.ny_tz = pytz.timezone('America/New_York')
        self.bangkok_tz = pytz.timezone('Asia/Bangkok')
        
        self.logger = logging.getLogger('AutoRepostBotV2')
    
    async def username_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocomplete function for username parameter"""
        accounts = self.account_manager.list_accounts()
        return [
            app_commands.Choice(name=account, value=account)
            for account in accounts
            if current.lower() in account.lower()
        ][:25]
    
    async def platform_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocomplete function for platform parameter"""
        platforms = [
            ('TikTok', 'tiktok'),
            ('YouTube', 'youtube'),
            ('Instagram', 'instagram'),
            ('All Platforms', 'all')
        ]
        return [
            app_commands.Choice(name=name, value=value)
            for name, value in platforms
            if current.lower() in name.lower() or current.lower() in value.lower()
        ]
    
    async def setup_hook(self):
        """Setup hook to register slash commands"""
        
        @self.command(name='syncnow')
        async def sync_commands(ctx):
            """Force sync slash commands to this server (instant)"""
            if ctx.channel.id != self.allowed_channel_id:
                return
            
            try:
                self.tree.copy_global_to(guild=ctx.guild)
                synced = await self.tree.sync(guild=ctx.guild)
                await ctx.send(f'✅ Synced {len(synced)} slash commands to this server! Try typing `/` now and you should see parameter fields.')
                self.logger.info(f"Guild-specific sync completed: {len(synced)} commands")
            except Exception as e:
                await ctx.send(f'❌ Sync failed: {e}')
                self.logger.error(f"Sync error: {e}")
        
        @self.tree.command(name="schedule", description="Schedule videos from Google Drive link")
        @app_commands.describe(
            drive_link="Google Drive file or folder link",
            username="Upload-Post account username"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def schedule(interaction: discord.Interaction, drive_link: str, username: str):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found. Use `/set_kpi {username} <limit>` first.")
                return
            
            try:
                file_id = self.drive_monitor.extract_file_id_from_link(drive_link)
                if not file_id:
                    await interaction.followup.send("❌ Invalid Drive link!")
                    return
                
                file_info = self.drive_monitor.get_file_info(file_id)
                if not file_info:
                    await interaction.followup.send("❌ Could not access file!")
                    return
                
                if file_info.get('mimeType', '').startswith('application/vnd.google-apps.folder'):
                    videos = self.drive_monitor.get_videos_from_folder(file_id)
                    if not videos:
                        await interaction.followup.send("❌ No videos found in folder!")
                        return
                else:
                    videos = [file_info]
                
                file_ids = [v['id'] for v in videos]
                filenames = [v['name'] for v in videos]
                
                # Get minimum remaining across all platforms for scheduling
                # CRITICAL: Must count BOTH posted AND already-scheduled posts
                remaining_dict = self.account_manager.get_remaining_posts(username)
                
                # Count pending scheduled posts for today
                today_scheduled = self.scheduling_queue.count_scheduled_posts_today(username)
                
                if remaining_dict is None:
                    remaining_kpi = None  # Unlimited
                elif isinstance(remaining_dict, dict):
                    # Get minimum remaining across all platforms, then subtract already-scheduled
                    min_remaining = min(remaining_dict.values()) if remaining_dict else 0
                    remaining_kpi = max(0, min_remaining - today_scheduled)
                else:
                    remaining_kpi = max(0, remaining_dict - today_scheduled)
                
                self.logger.info(f"Scheduling for {username}: {len(videos)} videos, {remaining_kpi} slots available today ({today_scheduled} already scheduled)")
                
                scheduled_posts = self.scheduling_queue.schedule_posts(username, file_ids, filenames, remaining_kpi)
                
                today_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'today']
                tomorrow_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'tomorrow']
                
                embed = discord.Embed(
                    title=f"✅ Scheduled {len(scheduled_posts)} Video(s)",
                    description=f"Account: **{username}**",
                    color=discord.Color.blue()
                )
                
                if today_posts:
                    first_today = datetime.fromisoformat(today_posts[0]['scheduled_at'])
                    bangkok_time = first_today.astimezone(self.bangkok_tz)
                    embed.add_field(
                        name=f"📅 Today ({len(today_posts)} video{'s' if len(today_posts) > 1 else ''})",
                        value=f"🇺🇸 NY: {first_today.strftime('%I:%M %p')}\n🇹🇭 Bangkok: {bangkok_time.strftime('%I:%M %p')}",
                        inline=False
                    )
                
                if tomorrow_posts:
                    embed.add_field(
                        name=f"📅 Tomorrow ({len(tomorrow_posts)} video{'s' if len(tomorrow_posts) > 1 else ''})",
                        value=f"Starting at 9:00 AM (KPI limit reached for today)",
                        inline=False
                    )
                
                for i, post in enumerate(scheduled_posts[:5], 1):
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                    ny_str = scheduled_time.strftime('%I:%M %p')
                    bangkok_str = bangkok_time.strftime('%I:%M %p')
                    ny_date = scheduled_time.strftime('%b %d')
                    bangkok_date = bangkok_time.strftime('%b %d')
                    day_emoji = "📍" if post.get('scheduled_for_day') == 'today' else "📆"
                    embed.add_field(
                        name=f"{day_emoji} #{i} {post['filename'][:30]}...",
                        value=f"🇺🇸 NY: {ny_str} ({ny_date}) • 🇹🇭 Bangkok: {bangkok_str} ({bangkok_date})",
                        inline=False
                    )
                
                if len(scheduled_posts) > 5:
                    embed.add_field(name="...", value=f"And {len(scheduled_posts) - 5} more", inline=False)
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                self.logger.error(f"Schedule error: {e}")
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="instantpost", description="Post video immediately")
        @app_commands.describe(
            drive_link="Google Drive file link",
            username="Upload-Post account username",
            platform="Platform to post to (default: all)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete, platform=self.platform_autocomplete)
        async def instantpost(interaction: discord.Interaction, drive_link: str, username: str, platform: str = 'all'):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found. Use `/set_kpi {username} <limit>` first.")
                return
            
            # Check KPI limits for target platforms
            target_platforms = [platform] if platform != 'all' else account.get('platforms', ['tiktok', 'youtube', 'instagram'])
            blocked_platforms = []
            allowed_platforms = []
            
            for p in target_platforms:
                if self.account_manager.can_post(username, p):
                    allowed_platforms.append(p)
                else:
                    blocked_platforms.append(p)
            
            if not allowed_platforms:
                status = self.account_manager.get_kpi_status(username)
                kpi_msg = "\n".join([f"{p.capitalize()}: {status['platforms'][p]['posts']}/{status['platforms'][p]['limit']}" for p in blocked_platforms])
                await interaction.followup.send(f"❌ **{username}** has reached KPI limit for all selected platforms!\n\n{kpi_msg}")
                return
            
            if blocked_platforms:
                await interaction.followup.send(f"⚠️ Skipping {', '.join(blocked_platforms)} - KPI limit reached. Posting to: {', '.join(allowed_platforms)}")
            
            try:
                file_id = self.drive_monitor.extract_file_id_from_link(drive_link)
                if not file_id:
                    await interaction.followup.send("❌ Invalid Drive link!")
                    return
                
                file_info = self.drive_monitor.get_file_info(file_id)
                if not file_info:
                    await interaction.followup.send("❌ Could not access file!")
                    return
                
                if file_info.get('mimeType', '').startswith('application/vnd.google-apps.folder'):
                    videos = self.drive_monitor.get_videos_from_folder(file_id)
                    if not videos:
                        await interaction.followup.send("❌ No videos found in folder!")
                        return
                    video = videos[0]
                else:
                    video = file_info
                
                filename = video['name']
                video_file_id = video['id']
                
                downloads_dir = self.config['storage']['downloads_dir']
                video_path = os.path.join(downloads_dir, filename)
                
                await interaction.followup.send(f"⬇️ Downloading: **{filename}**...")
                success = self.drive_monitor.download_video(video_file_id, video_path)
                
                if not success:
                    await interaction.followup.send("❌ Failed to download video!")
                    return
                
                await interaction.followup.send("🎨 Generating AI caption...")
                captions = self.caption_generator.generate_all_platform_captions(video_path)
                
                selected_platforms = None
                if platform != 'all':
                    selected_platforms = [platform]
                    await interaction.followup.send(f"📤 Uploading to {platform.upper()}...")
                else:
                    await interaction.followup.send("📤 Uploading to platforms...")
                
                result = self.uploader.upload_video(video_path, captions, username, selected_platforms)
                
                if result['success']:
                    self.account_manager.record_post(username, result['platforms'])
                    
                    platforms_str = ', '.join(result['platforms'])
                    await interaction.followup.send(f"✅ **Posted successfully to: {platforms_str}**")
                    
                    api_response = result.get('response', {})
                    if isinstance(api_response, dict) and 'results' in api_response:
                        for platform in result['platforms']:
                            platform_result = api_response.get('results', {}).get(platform, {})
                            video_url = platform_result.get('url')
                            if video_url:
                                await interaction.followup.send(f"🔗 {platform.capitalize()}: {video_url}")
                    
                    parent_folder_id = video.get('parents', [None])[0]
                    if parent_folder_id:
                        posted_folder_id = self.drive_monitor.get_or_create_posted_folder(parent_folder_id)
                        self.drive_monitor.move_file_to_folder(video_file_id, posted_folder_id)
                        await interaction.followup.send(f"📁 Moved video to 'Posted' folder")
                    
                    status = self.account_manager.get_kpi_status(username)
                    # Show per-platform KPI summary
                    kpi_summary = []
                    for p, pstatus in status['platforms'].items():
                        emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸'}.get(p, '📱')
                        if pstatus['limit'] == 'Unlimited':
                            kpi_summary.append(f"{emoji}{pstatus['posts']}")
                        else:
                            kpi_summary.append(f"{emoji}{pstatus['posts']}/{pstatus['limit']}")
                    await interaction.followup.send(f"📊 24-Hour KPI: {' | '.join(kpi_summary)}")
                else:
                    await interaction.followup.send(f"❌ Upload failed: {result.get('error', 'Unknown error')}")
                
                try:
                    os.remove(video_path)
                except:
                    pass
                    
            except Exception as e:
                self.logger.error(f"Instant post error: {e}")
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="kpi", description="View KPI status for an account")
        @app_commands.describe(username="Account username (leave empty for all accounts)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def kpi(interaction: discord.Interaction, username: Optional[str] = None):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            if username:
                status = self.account_manager.get_kpi_status(username)
                if not status:
                    await interaction.response.send_message(f"❌ Account **{username}** not found.", ephemeral=True)
                    return
                
                color = discord.Color.green() if status['can_post'] else discord.Color.red()
                
                embed = discord.Embed(
                    title=f"📊 KPI Status: {username} (Per Platform - 24h Rolling)",
                    color=color
                )
                
                # Per-platform breakdown
                platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸'}
                for platform, pstatus in status['platforms'].items():
                    emoji = platform_emojis.get(platform, '📱')
                    platform_name = platform.capitalize()
                    if pstatus['limit'] == 'Unlimited':
                        value = f"{pstatus['posts']} posts • Unlimited ✅"
                    else:
                        value = f"{pstatus['posts']}/{pstatus['limit']} • {pstatus['remaining']} remaining"
                        if pstatus['can_post']:
                            value += " ✅"
                        else:
                            value += " ❌"
                    embed.add_field(name=f"{emoji} {platform_name}", value=value, inline=False)
                
                # Summary
                embed.add_field(
                    name="📈 Total Posts (All Platforms)",
                    value=f"{status['total_posts']} posts in last 24 hours",
                    inline=False
                )
                
                await interaction.response.send_message(embed=embed)
            else:
                accounts = self.account_manager.list_accounts()
                if not accounts:
                    await interaction.response.send_message("📭 No accounts configured yet.", ephemeral=True)
                    return
                
                embed = discord.Embed(title="📊 All Account KPIs (Per Platform)", color=discord.Color.blue())
                
                for acc in accounts:
                    status = self.account_manager.get_kpi_status(acc)
                    # Build summary line
                    platform_summary = []
                    for platform, pstatus in status['platforms'].items():
                        emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸'}.get(platform, '📱')
                        if pstatus['limit'] == 'Unlimited':
                            platform_summary.append(f"{emoji}{pstatus['posts']}")
                        else:
                            platform_summary.append(f"{emoji}{pstatus['posts']}/{pstatus['limit']}")
                    
                    value = " | ".join(platform_summary) + f"\nTotal: {status['total_posts']} posts"
                    embed.add_field(name=acc, value=value, inline=False)
                
                await interaction.response.send_message(embed=embed)
        
        @self.tree.command(name="set_kpi", description="Set daily post limit for an account (0 = unlimited)")
        @app_commands.describe(
            username="Account username",
            limit="Daily post limit (0 for unlimited, 1-100 for limit)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def set_kpi(interaction: discord.Interaction, username: str, limit: int):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            if limit < 0 or limit > 100:
                await interaction.response.send_message("❌ KPI limit must be between 0 (unlimited) and 100", ephemeral=True)
                return
            
            kpi_value = None if limit == 0 else limit
            self.account_manager.add_account(username, kpi_value)
            
            limit_text = "Unlimited" if limit == 0 else f"{limit} posts"
            
            embed = discord.Embed(
                title="✅ KPI Limit Set",
                description=f"Account: **{username}**\nDaily Limit: **{limit_text}**",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        
        @self.tree.command(name="scheduled", description="View scheduled posts")
        @app_commands.describe(username="Account username (leave empty for all)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def scheduled(interaction: discord.Interaction, username: Optional[str] = None):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            if username:
                posts = self.scheduling_queue.get_user_scheduled_posts(username)
                if not posts:
                    await interaction.response.send_message(f"📭 No scheduled posts for **{username}**", ephemeral=True)
                    return
                
                # Sort posts by scheduled time
                posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                
                embed = discord.Embed(
                    title=f"📅 Scheduled Posts: {username}",
                    description=f"{len(posts)} pending post(s)",
                    color=discord.Color.blue()
                )
                
                for i, post in enumerate(posts_sorted[:10], 1):
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                    ny_str = scheduled_time.strftime('%I:%M %p')
                    bangkok_str = bangkok_time.strftime('%I:%M %p')
                    ny_date = scheduled_time.strftime('%b %d')
                    bangkok_date = bangkok_time.strftime('%b %d')
                    embed.add_field(
                        name=f"#{i} {post['filename'][:40]}",
                        value=f"🇺🇸 NY: {ny_str} ({ny_date}) • 🇹🇭 Bangkok: {bangkok_str} ({bangkok_date})",
                        inline=False
                    )
                
                if len(posts) > 10:
                    embed.add_field(name="...", value=f"And {len(posts) - 10} more", inline=False)
                    # Add View More button
                    view = ScheduleView(posts_sorted, username, self.ny_tz, self.bangkok_tz)
                    await interaction.response.send_message(embed=embed, view=view)
                else:
                    await interaction.response.send_message(embed=embed)
            else:
                all_posts = self.scheduling_queue.get_pending_posts()
                if not all_posts:
                    await interaction.response.send_message("📭 No scheduled posts", ephemeral=True)
                    return
                
                by_user = {}
                for post in all_posts:
                    user = post['username']
                    if user not in by_user:
                        by_user[user] = []
                    by_user[user].append(post)
                
                embed = discord.Embed(
                    title="📅 All Scheduled Posts",
                    description=f"{len(all_posts)} total pending post(s)",
                    color=discord.Color.blue()
                )
                
                for user, posts in by_user.items():
                    posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                    posts_text = ""
                    for post in posts_sorted[:5]:
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        time_str = scheduled_time.strftime('%I:%M %p')
                        date_str = scheduled_time.strftime('%b %d')
                        posts_text += f"• {time_str} ({date_str})\n"
                    
                    if len(posts) > 5:
                        posts_text += f"_...and {len(posts) - 5} more_"
                    
                    embed.add_field(
                        name=f"{user} - {len(posts)} post(s)", 
                        value=posts_text, 
                        inline=True
                    )
                
                await interaction.response.send_message(embed=embed)
        
        @self.tree.command(name="status", description="View system status")
        async def status(interaction: discord.Interaction):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            accounts = self.account_manager.list_accounts()
            all_pending = self.scheduling_queue.get_pending_posts()
            
            embed = discord.Embed(
                title="🤖 Auto-Repost Bot Status",
                color=discord.Color.blue()
            )
            
            embed.add_field(name="Accounts", value=str(len(accounts)), inline=True)
            embed.add_field(name="Total Scheduled", value=str(len(all_pending)), inline=True)
            embed.add_field(name="Scheduler", value="🟢 Active", inline=True)
            
            if accounts:
                # Scheduled posts per account
                scheduled_by_account = {}
                for post in all_pending:
                    username = post['username']
                    scheduled_by_account[username] = scheduled_by_account.get(username, 0) + 1
                
                scheduled_text = ""
                for acc in accounts[:5]:
                    count = scheduled_by_account.get(acc, 0)
                    scheduled_text += f"**{acc}**: {count} scheduled\n"
                embed.add_field(name="📅 Scheduled Posts", value=scheduled_text or "No posts scheduled", inline=False)
                
                # Posted in last 24h per account
                posted_text = ""
                for acc in accounts[:5]:
                    status = self.account_manager.get_kpi_status(acc)
                    if status:
                        total = status['total_posts']
                        limit = status['kpi_limit']
                        posted_text += f"**{acc}**: {total} posted (limit: {limit})\n"
                embed.add_field(name="📊 Posted (Last 24 Hours)", value=posted_text or "No posts", inline=False)
            
            await interaction.response.send_message(embed=embed)
        
        await self.tree.sync()
        self.logger.info("Slash commands synced with Discord")
    
    @tasks.loop(minutes=1)
    async def scheduler_loop(self):
        """Background task to process scheduled posts"""
        try:
            due_posts = self.scheduling_queue.get_due_posts()
            
            for post in due_posts:
                try:
                    username = post['username']
                    file_id = post['drive_file_id']
                    filename = post['filename']
                    
                    account = self.account_manager.get_account(username)
                    if not account:
                        self.scheduling_queue.mark_as_failed(post['id'], "Account not found")
                        continue
                    
                    if not self.account_manager.can_post(username):
                        self.scheduling_queue.mark_as_failed(post['id'], "KPI limit reached")
                        if self.notification_channel:
                            await self.notification_channel.send(
                                f"⚠️ Skipped scheduled post for **{username}** - KPI limit reached"
                            )
                        continue
                    
                    downloads_dir = self.config['storage']['downloads_dir']
                    video_path = os.path.join(downloads_dir, filename)
                    
                    if self.notification_channel:
                        await self.notification_channel.send(f"🕐 Posting scheduled video for **{username}**: {filename}")
                    
                    success = self.drive_monitor.download_video(file_id, video_path)
                    if not success:
                        self.scheduling_queue.mark_as_failed(post['id'], "Download failed")
                        continue
                    
                    captions = self.caption_generator.generate_all_platform_captions(video_path)
                    result = self.uploader.upload_video(video_path, captions, username)
                    
                    if result['success']:
                        self.scheduling_queue.mark_as_posted(post['id'])
                        self.account_manager.record_post(username, result['platforms'])
                        
                        if self.notification_channel:
                            platforms_str = ', '.join(result['platforms'])
                            await self.notification_channel.send(
                                f"✅ **Scheduled post completed!**\n"
                                f"Account: {username}\n"
                                f"Platforms: {platforms_str}"
                            )
                            
                            api_response = result.get('response', {})
                            if isinstance(api_response, dict) and 'results' in api_response:
                                for platform in result['platforms']:
                                    platform_result = api_response.get('results', {}).get(platform, {})
                                    video_url = platform_result.get('url')
                                    if video_url:
                                        await self.notification_channel.send(f"🔗 {platform.capitalize()}: {video_url}")
                        
                        file_info = self.drive_monitor.get_file_info(file_id)
                        if file_info:
                            parent_folder_id = file_info.get('parents', [None])[0]
                            if parent_folder_id:
                                posted_folder_id = self.drive_monitor.get_or_create_posted_folder(parent_folder_id)
                                self.drive_monitor.move_file_to_folder(file_id, posted_folder_id)
                    else:
                        self.scheduling_queue.mark_as_failed(post['id'], result.get('error', 'Unknown error'))
                    
                    try:
                        os.remove(video_path)
                    except:
                        pass
                    
                except Exception as e:
                    self.logger.error(f"Error processing scheduled post: {e}")
                    self.scheduling_queue.mark_as_failed(post['id'], str(e))
                
        except Exception as e:
            self.logger.error(f"Error in scheduler loop: {e}")
    
    @scheduler_loop.before_loop
    async def before_scheduler_loop(self):
        """Wait until bot is ready"""
        await self.wait_until_ready()
    
    async def on_ready(self):
        """Called when bot is ready"""
        self.logger.info(f'Bot logged in as {self.user.name}')
        print(f'✅ Bot is ready! Logged in as {self.user.name}')
        print(f'📅 Scheduler is running (checking every minute)')
        
        if not self.scheduler_loop.is_running():
            self.scheduler_loop.start()
        
        for guild in self.guilds:
            channel = guild.get_channel(self.allowed_channel_id)
            if channel and channel.permissions_for(guild.me).send_messages:
                self.notification_channel = channel
                
                accounts = self.account_manager.list_accounts()
                
                embed = discord.Embed(
                    title="🤖 Auto-Repost Bot is LIVE!",
                    description="Multi-account video scheduling system ready",
                    color=discord.Color.green()
                )
                embed.add_field(name="Status", value="✅ Online", inline=True)
                embed.add_field(name="Scheduler", value="🟢 Active (checks every minute)", inline=True)
                embed.add_field(name="Accounts", value=str(len(accounts)), inline=True)
                
                if accounts:
                    kpi_lines = []
                    for acc in accounts[:3]:
                        status = self.account_manager.get_kpi_status(acc)
                        # Show per-platform summary
                        platform_summary = []
                        for p, pstatus in status['platforms'].items():
                            emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸'}.get(p, '📱')
                            if pstatus['limit'] == 'Unlimited':
                                platform_summary.append(f"{emoji}{pstatus['posts']}")
                            else:
                                platform_summary.append(f"{emoji}{pstatus['posts']}/{pstatus['limit']}")
                        kpi_lines.append(f"**{acc}**: {' | '.join(platform_summary)}")
                    kpi_status = "\n".join(kpi_lines)
                    embed.add_field(name="24-Hour KPIs (Per Platform)", value=kpi_status, inline=False)
                
                embed.add_field(
                    name="📁 Auto-Organization",
                    value="✅ Videos automatically moved to 'Posted' folder after upload",
                    inline=False
                )
                embed.set_footer(text="Ready to schedule your videos! Use slash commands (/) to see all options")
                
                await channel.send(embed=embed)
                self.logger.info(f"Sent startup notification to {channel.name}")
                break


def run_bot_v2(config: Dict):
    """Run the V2 Discord bot"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(config['storage']['logs_dir'], 'bot.log')),
            logging.StreamHandler()
        ]
    )
    
    bot = AutoRepostBotV2(config)
    bot.run(config['discord']['bot_token'])

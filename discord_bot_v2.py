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
from concurrent.futures import ThreadPoolExecutor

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
        self.executor = ThreadPoolExecutor(max_workers=2)
    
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
                
                # Check if all files were duplicates
                if not scheduled_posts:
                    await interaction.followup.send(
                        f"⚠️ **No videos scheduled!**\n\n"
                        f"All {len(videos)} video(s) are already scheduled or posted for **{username}**.\n"
                        f"Use `/debug_duplicates` to check for duplicates in the queue."
                    )
                    return
                
                skipped = len(videos) - len(scheduled_posts)
                
                today_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'today']
                tomorrow_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'tomorrow']
                
                embed = discord.Embed(
                    title=f"✅ Scheduled {len(scheduled_posts)} Video(s)",
                    description=f"Account: **{username}**" + (f"\n⚠️ Skipped {skipped} duplicate(s)" if skipped > 0 else ""),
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
        
        @self.tree.command(name="debug_schedule", description="[DEBUG] Show detailed schedule information")
        @app_commands.describe(username="Account username (leave empty for all)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def debug_schedule(interaction: discord.Interaction, username: str = None):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                if username:
                    posts = self.scheduling_queue.get_pending_by_username(username)
                    title = f"🔍 Debug Schedule: {username}"
                else:
                    posts = self.scheduling_queue.get_pending_posts()
                    title = "🔍 Debug Schedule: All Accounts"
                
                if not posts:
                    await interaction.followup.send(f"No scheduled posts found{f' for {username}' if username else ''}")
                    return
                
                posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                
                # Group by day
                by_day = {}
                for post in posts_sorted:
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    day_key = scheduled_time.strftime('%Y-%m-%d')
                    if day_key not in by_day:
                        by_day[day_key] = []
                    by_day[day_key].append(post)
                
                embed = discord.Embed(
                    title=title,
                    description=f"**Total Posts:** {len(posts)}\n**Days Covered:** {len(by_day)}",
                    color=discord.Color.orange()
                )
                
                # Show ALL days and ALL posts
                for day_key in sorted(by_day.keys()):
                    day_posts = by_day[day_key]
                    day_date = datetime.strptime(day_key, '%Y-%m-%d').strftime('%B %d, %Y')
                    
                    # Show ALL posts for this day
                    times_text = ""
                    for post in day_posts:
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        time_str = scheduled_time.strftime('%I:%M %p')
                        file_id = post['drive_file_id'][:15]
                        times_text += f"• {time_str} - File: ...{file_id}\n"
                    
                    # Discord embed field limit is 1024 chars
                    # If too long, split into multiple fields
                    if len(times_text) > 1000:
                        chunks = []
                        current_chunk = ""
                        for line in times_text.split('\n'):
                            if len(current_chunk) + len(line) + 1 > 1000:
                                chunks.append(current_chunk)
                                current_chunk = ""
                            current_chunk += line + "\n"
                        if current_chunk:
                            chunks.append(current_chunk)
                        
                        for i, chunk in enumerate(chunks):
                            field_name = f"{day_date} ({len(day_posts)} posts)" if i == 0 else f"{day_date} (continued)"
                            embed.add_field(
                                name=field_name,
                                value=chunk,
                                inline=False
                            )
                    else:
                        embed.add_field(
                            name=f"{day_date} ({len(day_posts)} posts)",
                            value=times_text,
                            inline=False
                        )
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="debug_duplicates", description="[DEBUG] Check for duplicate file IDs in schedule")
        async def debug_duplicates(interaction: discord.Interaction):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                all_posts = self.scheduling_queue.queue
                processed = self.drive_monitor._get_processed_files()
                
                # Find duplicates in schedule
                file_ids = [p['drive_file_id'] for p in all_posts if p['status'] in ['pending', 'posted']]
                duplicates_in_schedule = {}
                for file_id in file_ids:
                    count = file_ids.count(file_id)
                    if count > 1:
                        duplicates_in_schedule[file_id] = count
                
                # Find pending posts of already processed files
                pending_but_processed = []
                for post in all_posts:
                    if post['status'] == 'pending' and post['drive_file_id'] in processed:
                        pending_but_processed.append(post)
                
                embed = discord.Embed(
                    title="🔍 Duplicate Check Results",
                    color=discord.Color.red() if (duplicates_in_schedule or pending_but_processed) else discord.Color.green()
                )
                
                embed.add_field(name="Total Posts in Queue", value=str(len(all_posts)), inline=True)
                embed.add_field(name="Processed Files Tracked", value=str(len(processed)), inline=True)
                embed.add_field(name="Unique File IDs", value=str(len(set(file_ids))), inline=True)
                
                if duplicates_in_schedule:
                    dup_text = ""
                    for file_id, count in list(duplicates_in_schedule.items())[:5]:
                        dup_text += f"• `{file_id[:20]}...` appears {count} times\n"
                    if len(duplicates_in_schedule) > 5:
                        dup_text += f"_...and {len(duplicates_in_schedule) - 5} more_"
                    embed.add_field(name="⚠️ Duplicates in Schedule", value=dup_text, inline=False)
                else:
                    embed.add_field(name="✅ Duplicates in Schedule", value="None found", inline=False)
                
                if pending_but_processed:
                    pbp_text = ""
                    for post in pending_but_processed[:5]:
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        time_str = scheduled_time.strftime('%b %d %I:%M %p')
                        pbp_text += f"• {post['username']}: {time_str}\n"
                    if len(pending_but_processed) > 5:
                        pbp_text += f"_...and {len(pending_but_processed) - 5} more_"
                    embed.add_field(name="⚠️ Pending But Already Processed", value=pbp_text, inline=False)
                else:
                    embed.add_field(name="✅ Pending But Already Processed", value="None found", inline=False)
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="debug_logs", description="[DEBUG] Show recent system logs")
        async def debug_logs(interaction: discord.Interaction):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                log_file = "logs/bot.log"
                if os.path.exists(log_file):
                    with open(log_file, 'r') as f:
                        lines = f.readlines()
                        recent_lines = lines[-30:]  # Last 30 lines
                    
                    log_text = "```\n" + "".join(recent_lines[-1500:]) + "\n```"  # Max 1500 chars
                    
                    embed = discord.Embed(
                        title="📋 Recent System Logs",
                        description=log_text[:4000],  # Discord limit
                        color=discord.Color.blue()
                    )
                    embed.set_footer(text="Showing last 30 log entries")
                else:
                    embed = discord.Embed(
                        title="📋 Recent System Logs",
                        description="No log file found",
                        color=discord.Color.light_gray()
                    )
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="copy_schedule", description="Get schedule in copyable text format")
        @app_commands.describe(username="Account username (leave empty for all)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def copy_schedule(interaction: discord.Interaction, username: str = None):
            if interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                if username:
                    posts = self.scheduling_queue.get_pending_by_username(username)
                    title = f"Schedule for {username}"
                else:
                    posts = self.scheduling_queue.get_pending_posts()
                    title = "Full Schedule - All Accounts"
                
                if not posts:
                    await interaction.followup.send(f"No scheduled posts found{f' for {username}' if username else ''}")
                    return
                
                posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                
                # Group by day
                by_day = {}
                for post in posts_sorted:
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    day_key = scheduled_time.strftime('%Y-%m-%d')
                    if day_key not in by_day:
                        by_day[day_key] = []
                    by_day[day_key].append(post)
                
                # Build summary first
                summary = f"**{title}**\n"
                summary += f"📊 Total Posts: {len(posts)} | Days: {len(by_day)}\n"
                summary += f"🕐 Generated: {datetime.now(self.ny_tz).strftime('%Y-%m-%d %I:%M %p ET')}\n\n"
                
                # Show posts per day summary
                summary += "**Posts per day:**\n"
                for day_key in sorted(by_day.keys()):
                    day_posts = by_day[day_key]
                    day_date = datetime.strptime(day_key, '%Y-%m-%d').strftime('%b %d, %Y')
                    summary += f"• {day_date}: {len(day_posts)} posts\n"
                
                await interaction.followup.send(summary)
                
                # Build copyable text
                text_output = f"=== {title} ===\n"
                text_output += f"Total Posts: {len(posts)} | Days: {len(by_day)}\n"
                text_output += f"Generated: {datetime.now(self.ny_tz).strftime('%Y-%m-%d %I:%M %p ET')}\n\n"
                
                for day_key in sorted(by_day.keys()):
                    day_posts = by_day[day_key]
                    day_date = datetime.strptime(day_key, '%Y-%m-%d').strftime('%B %d, %Y (%A)')
                    
                    text_output += f"📅 {day_date} - {len(day_posts)} posts\n"
                    text_output += "-" * 60 + "\n"
                    
                    for i, post in enumerate(day_posts, 1):
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                        
                        ny_time = scheduled_time.strftime('%I:%M %p')
                        bk_time = bangkok_time.strftime('%I:%M %p')
                        file_id = post['drive_file_id'][:20]
                        filename = post['filename'][:40]
                        user = post['username']
                        
                        text_output += f"{i:2}. {ny_time} ET | {bk_time} BKK"
                        if not username:
                            text_output += f" | {user}"
                        text_output += f"\n    {filename}\n    File: ...{file_id}\n"
                    
                    text_output += "\n"
                
                # Discord has a 2000 char limit, so chunk if needed
                if len(text_output) <= 1900:
                    await interaction.followup.send(f"```\n{text_output}\n```")
                else:
                    # Send in chunks
                    chunks = []
                    current_chunk = "```\n"
                    
                    for line in text_output.split('\n'):
                        if len(current_chunk) + len(line) + 10 > 1900:
                            current_chunk += "\n```"
                            chunks.append(current_chunk)
                            current_chunk = "```\n"
                        current_chunk += line + "\n"
                    
                    if current_chunk != "```\n":
                        current_chunk += "```"
                        chunks.append(current_chunk)
                    
                    for chunk in chunks:
                        await interaction.followup.send(chunk)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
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
                    
                    # Run blocking operations in thread executor to avoid blocking Discord event loop
                    loop = asyncio.get_event_loop()
                    
                    success = await loop.run_in_executor(
                        self.executor, 
                        self.drive_monitor.download_video, 
                        file_id, 
                        video_path
                    )
                    if not success:
                        self.scheduling_queue.mark_as_failed(post['id'], "Download failed")
                        continue
                    
                    captions = await loop.run_in_executor(
                        self.executor,
                        self.caption_generator.generate_all_platform_captions,
                        video_path
                    )
                    
                    result = await loop.run_in_executor(
                        self.executor,
                        self.uploader.upload_video,
                        video_path,
                        captions,
                        username
                    )
                    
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

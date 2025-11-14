"""
Google Drive Monitor Module
Monitors Google Drive folder for new video files
"""

import os
import json
import logging
from typing import Dict, List
from datetime import datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'


SCOPES = ['https://www.googleapis.com/auth/drive']


class GoogleDriveMonitor:
    """Monitor Google Drive folder for new video files"""
    
    def __init__(self, config: Dict):
        self.config = config
        self.credentials_file = config['google_drive']['credentials_file']
        self.token_file = config['google_drive']['token_file']
        self.folder_id = config['google_drive']['watch_folder_id']
        self.processed_files_path = config['storage']['processed_files']
        self.logger = logging.getLogger('GoogleDriveMonitor')
        self.service = None
        self._authenticate()
    
    def _authenticate(self):
        """Authenticate with Google Drive API"""
        try:
            creds = None
            if os.path.exists(self.token_file):
                creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                else:
                    flow = InstalledAppFlow.from_client_secrets_file(
                        self.credentials_file, SCOPES
                    )
                    flow.redirect_uri = 'http://localhost'
                    auth_url, _ = flow.authorization_url(prompt='consent')
                    print('\n' + '='*60)
                    print('GOOGLE DRIVE AUTHORIZATION')
                    print('='*60)
                    print('1. Visit this URL in your browser:')
                    print(auth_url)
                    print('\n2. After authorizing, copy the ENTIRE URL from your')
                    print('   browser address bar (it will start with localhost)')
                    print('\n3. Paste it below and press Enter')
                    print('='*60 + '\n')
                    redirect_response = input('Paste the full redirect URL here: ').strip()
                    flow.fetch_token(authorization_response=redirect_response)
                    creds = flow.credentials
                with open(self.token_file, 'w') as token:
                    token.write(creds.to_json())
            self.service = build('drive', 'v3', credentials=creds)
            self.logger.info("Successfully authenticated with Google Drive")
        except Exception as e:
            self.logger.error(f"Authentication failed: {e}")
            raise
    
    def get_new_videos(self) -> List[Dict]:
        """Get list of new video files"""
        try:
            # CRITICAL: Only accept actual video files by mimetype, exclude Google Docs/Sheets/etc
            query = f"'{self.folder_id}' in parents and mimeType contains 'video/' and not mimeType contains 'google-apps'"
            results = self.service.files().list(
                q=query,
                pageSize=100,
                fields="files(id, name, mimeType, createdTime, description)",
                orderBy="createdTime desc"
            ).execute()
            files = results.get('files', [])
            processed = self._get_processed_files()
            new_files = [f for f in files if f['id'] not in processed]
            return new_files
        except Exception as e:
            self.logger.error(f"Error fetching videos: {e}")
            return []
    
    def _get_processed_files(self) -> List[str]:
        """Get list of processed file IDs"""
        try:
            if os.path.exists(self.processed_files_path):
                with open(self.processed_files_path, 'r') as f:
                    return json.load(f).get('processed_files', [])
        except:
            pass
        return []
    
    def mark_as_processed(self, file_id: str):
        """Mark file as processed"""
        processed = self._get_processed_files()
        if file_id not in processed:
            processed.append(file_id)
        os.makedirs(os.path.dirname(self.processed_files_path), exist_ok=True)
        with open(self.processed_files_path, 'w') as f:
            json.dump({'processed_files': processed}, f)
    
    def find_file_by_name(self, filename: str, folder_id: str = None) -> dict:
        """Search for a file by name in Google Drive, optionally within a specific folder
        
        Args:
            filename: Name of the file to search for
            folder_id: Optional folder ID to scope the search
            
        Returns:
            Dict with file metadata if found, None otherwise
        """
        try:
            # Escape single quotes in filename for Drive API query
            escaped_filename = filename.replace("'", "\\'")
            
            # Build query - search by name, optionally scoped to folder
            if folder_id:
                query = f"name='{escaped_filename}' and '{folder_id}' in parents and trashed=false"
            else:
                query = f"name='{escaped_filename}' and trashed=false"
            
            results = self.service.files().list(
                q=query,
                pageSize=10,
                fields="files(id, name, mimeType, parents)",
                orderBy="modifiedTime desc"
            ).execute()
            
            files = results.get('files', [])
            if files:
                self.logger.info(f"Found file '{filename}' with ID: {files[0]['id']}")
                return files[0]
            else:
                self.logger.warning(f"File '{filename}' not found in Drive")
                return None
        except Exception as e:
            self.logger.error(f"Error searching for file: {e}")
            return None
    
    def download_video(self, file_id: str, output_path: str, filename: str = None, folder_id: str = None) -> dict:
        """Download video from Google Drive with automatic file ID refresh
        
        Args:
            file_id: Google Drive file ID to download
            output_path: Local path to save the file
            filename: Optional filename for ID refresh if file is not found
            folder_id: Optional folder ID to scope the search for refresh
            
        Returns:
            Dict with 'success' (bool), 'file_id' (str), 'id_refreshed' (bool), 'error' (str)
        """
        try:
            request = self.service.files().get_media(fileId=file_id)
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            with open(output_path, 'wb') as fh:
                downloader = MediaIoBaseDownload(fh, request)
                done = False
                while not done:
                    status, done = downloader.next_chunk()
            return {'success': True, 'file_id': file_id}
        except Exception as e:
            error_str = str(e)
            
            if 'File not found' in error_str or '404' in error_str:
                if filename:
                    self.logger.warning(f"File ID {file_id} is stale. Attempting to find file by name: {filename}")
                    
                    found_file = self.find_file_by_name(filename, folder_id)
                    
                    if found_file:
                        new_file_id = found_file['id']
                        self.logger.info(f"Found fresh file ID: {new_file_id}. Retrying download...")
                        
                        try:
                            request = self.service.files().get_media(fileId=new_file_id)
                            with open(output_path, 'wb') as fh:
                                downloader = MediaIoBaseDownload(fh, request)
                                done = False
                                while not done:
                                    status, done = downloader.next_chunk()
                            return {'success': True, 'file_id': new_file_id, 'id_refreshed': True}
                        except Exception as retry_error:
                            self.logger.error(f"Error downloading with refreshed ID: {retry_error}")
                            return {'success': False, 'error': str(retry_error)}
                    else:
                        self.logger.error(f"Could not find file '{filename}' in Google Drive")
                        return {'success': False, 'error': f"File '{filename}' not found in Drive"}
                else:
                    self.logger.error(f"File not found and no filename provided for refresh: {e}")
                    return {'success': False, 'error': str(e)}
            else:
                self.logger.error(f"Error downloading: {e}")
                return {'success': False, 'error': str(e)}
    
    def create_folder(self, folder_name: str, parent_folder_id: str) -> str:
        """Create a folder in Google Drive
        
        Returns:
            Created folder ID
        """
        try:
            file_metadata = {
                'name': folder_name,
                'mimeType': 'application/vnd.google-apps.folder',
                'parents': [parent_folder_id]
            }
            folder = self.service.files().create(body=file_metadata, fields='id').execute()
            folder_id = folder.get('id')
            self.logger.info(f"Created folder '{folder_name}' with ID: {folder_id}")
            return folder_id
        except Exception as e:
            self.logger.error(f"Error creating folder: {e}")
            return None
    
    def find_folder_by_name(self, folder_name: str, parent_folder_id: str) -> str:
        """Find a folder by name in a parent folder
        
        Returns:
            Folder ID if found, None otherwise
        """
        try:
            query = f"name='{folder_name}' and '{parent_folder_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
            results = self.service.files().list(
                q=query,
                spaces='drive',
                fields='files(id, name)'
            ).execute()
            files = results.get('files', [])
            if files:
                return files[0]['id']
            return None
        except Exception as e:
            self.logger.error(f"Error finding folder: {e}")
            return None
    
    def get_or_create_posted_folder(self, parent_folder_id: str) -> str:
        """Get or create 'Posted' folder in parent folder
        
        Returns:
            Posted folder ID
        """
        posted_folder_id = self.find_folder_by_name('Posted', parent_folder_id)
        if not posted_folder_id:
            posted_folder_id = self.create_folder('Posted', parent_folder_id)
        return posted_folder_id
    
    def get_or_create_failed_folder(self, parent_folder_id: str) -> str:
        """Get or create 'Failed to Post' folder in parent folder
        
        Returns:
            Failed folder ID
        """
        failed_folder_id = self.find_folder_by_name('Failed to Post', parent_folder_id)
        if not failed_folder_id:
            failed_folder_id = self.create_folder('Failed to Post', parent_folder_id)
        return failed_folder_id
    
    def move_file_to_folder(self, file_id: str, destination_folder_id: str) -> bool:
        """Move a file to a different folder
        
        Args:
            file_id: ID of file to move
            destination_folder_id: ID of destination folder
        
        Returns:
            True if successful
        """
        try:
            file = self.service.files().get(fileId=file_id, fields='parents').execute()
            previous_parents = ','.join(file.get('parents', []))
            
            self.service.files().update(
                fileId=file_id,
                addParents=destination_folder_id,
                removeParents=previous_parents,
                fields='id, parents'
            ).execute()
            
            self.logger.info(f"Moved file {file_id} to folder {destination_folder_id}")
            return True
        except Exception as e:
            self.logger.error(f"Error moving file: {e}")
            return False
    
    def get_file_info(self, file_id: str) -> Dict:
        """Get file information by ID
        
        Returns:
            File metadata dict
        """
        try:
            file = self.service.files().get(
                fileId=file_id,
                fields='id, name, mimeType, parents, createdTime'
            ).execute()
            return file
        except Exception as e:
            self.logger.error(f"Error getting file info: {e}")
            return None
    
    def extract_file_id_from_link(self, drive_link: str) -> str:
        """Extract file ID from Google Drive link
        
        Supports formats:
        - https://drive.google.com/file/d/FILE_ID/view
        - https://drive.google.com/open?id=FILE_ID
        - https://drive.google.com/uc?id=FILE_ID
        - https://drive.google.com/folders/FOLDER_ID
        
        Returns:
            File/Folder ID or None
        """
        import re
        patterns = [
            r'/file/d/([a-zA-Z0-9_-]+)',
            r'/folders/([a-zA-Z0-9_-]+)',
            r'[?&]id=([a-zA-Z0-9_-]+)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, drive_link)
            if match:
                return match.group(1)
        
        return None
    
    def get_videos_from_folder(self, folder_id: str, recursive: bool = True) -> List[Dict]:
        """Get all media files (videos and images) from a folder (and optionally subfolders)
        
        Args:
            folder_id: Google Drive folder ID
            recursive: If True, scans all subfolders recursively (default: True)
        
        Returns:
            List of media file metadata (videos and images only)
        """
        all_videos = []
        
        try:
            # Get ONLY videos and images - Block ALL other file types (Google Docs, PDFs, etc.)
            query = f"'{folder_id}' in parents and (mimeType contains 'video/' or mimeType contains 'image/') and not mimeType contains 'google-apps' and trashed=false"
            results = self.service.files().list(
                q=query,
                pageSize=100,
                fields="files(id, name, mimeType, createdTime)",
                orderBy="createdTime desc"
            ).execute()
            videos = results.get('files', [])
            
            # Double-check: Filter by extension as second line of defense
            allowed_extensions = {
                # Video formats
                '.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv', '.wmv', '.m4v', '.3gp',
                # Image formats
                '.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic', '.heif'
            }
            
            for file in videos:
                filename = file.get('name', '').lower()
                mime_type = file.get('mimeType', '')
                
                # Accept files that have valid extension OR valid MIME type
                has_valid_extension = any(filename.endswith(ext) for ext in allowed_extensions)
                has_valid_mime = mime_type.startswith('video/') or mime_type.startswith('image/')
                
                if has_valid_extension or has_valid_mime:
                    all_videos.append(file)
                else:
                    self.logger.warning(f"Skipping non-media file: {file.get('name')} (MIME: {mime_type})")
            
            # If recursive, scan subfolders
            if recursive:
                subfolder_query = f"'{folder_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
                subfolder_results = self.service.files().list(
                    q=subfolder_query,
                    pageSize=100,
                    fields="files(id, name)"
                ).execute()
                subfolders = subfolder_results.get('files', [])
                
                # Filter out "Posted" and "Failed to Post" folders to avoid re-scanning
                subfolders = [f for f in subfolders if f['name'].lower() not in ['posted', 'failed to post']]
                
                if subfolders:
                    self.logger.info(f"🔍 Found {len(subfolders)} subfolders, scanning recursively...")
                
                # Recursively scan each subfolder
                for subfolder in subfolders:
                    subfolder_videos = self.get_videos_from_folder(subfolder['id'], recursive=True)
                    all_videos.extend(subfolder_videos)
            
            return all_videos
            
        except Exception as e:
            self.logger.error(f"Error getting videos from folder: {e}")
            return []

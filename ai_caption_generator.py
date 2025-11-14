"""
AI Caption Generator Module
Generates platform-specific captions using OpenAI GPT-4
"""

import os
import cv2
import base64
import logging
import subprocess
import tempfile
from typing import Dict, List, Optional
from openai import OpenAI


class AICaptionGenerator:
    """Generate AI-powered captions for videos"""
    
    def __init__(self, config: Dict):
        """Initialize the AI caption generator"""
        self.config = config
        self.api_key = config['openai']['api_key']
        self.model = config['openai'].get('model', 'gpt-4o-mini')
        self.max_tokens = config['openai'].get('max_tokens', 500)
        self.brand_voice = config['ai_caption'].get('brand_voice', 'energetic')
        self.platform_settings = config['platforms']['platform_settings']
        
        self.client = OpenAI(api_key=self.api_key)
        self.logger = logging.getLogger('AICaptionGenerator')
        
        self._transcript_cache = {}
        
        self.max_tokens = 150
        
        self.brand_voices = {
            'energetic': {
                'description': 'Use exclamation marks, hype words, and excitement',
                'tone': 'enthusiastic, high-energy, viral-worthy'
            },
            'professional': {
                'description': 'Use formal language, focus on value and expertise',
                'tone': 'professional, authoritative, informative'
            },
            'casual': {
                'description': 'Use conversational tone, relatable and friendly',
                'tone': 'casual, friendly, approachable'
            },
            'funny': {
                'description': 'Use humor, wit, memes, and trending jokes',
                'tone': 'humorous, entertaining, playful'
            },
            'inspirational': {
                'description': 'Use motivational language, uplifting words, positive vibes',
                'tone': 'inspirational, motivating, empowering'
            }
        }
    
    def extract_video_frames(self, video_path: str, num_frames: int = 10) -> List[str]:
        """Extract key frames from video (spread evenly) and encode as base64"""
        try:
            self.logger.info(f"Extracting {num_frames} frames from video (spread across entire duration)")
            
            video = cv2.VideoCapture(video_path)
            total_frames = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
            
            if total_frames == 0:
                self.logger.error("Could not read video frames")
                return []
            
            frame_positions = [int(total_frames * (i + 1) / (num_frames + 1)) for i in range(num_frames)]
            
            frames_base64 = []
            for pos in frame_positions:
                video.set(cv2.CAP_PROP_POS_FRAMES, pos)
                ret, frame = video.read()
                
                if ret:
                    frame = cv2.resize(frame, (512, 512))
                    _, buffer = cv2.imencode('.jpg', frame)
                    frame_base64 = base64.b64encode(buffer).decode('utf-8')
                    frames_base64.append(frame_base64)
            
            video.release()
            
            self.logger.info(f"Successfully extracted {len(frames_base64)} frames")
            return frames_base64
            
        except Exception as e:
            self.logger.error(f"Error extracting frames: {e}")
            return []
    
    def clear_cache(self, video_path: Optional[str] = None):
        """Clear transcript cache for a specific video or all videos"""
        if video_path:
            self._transcript_cache.pop(video_path, None)
            self.logger.info(f"Cleared transcript cache for {video_path}")
        else:
            self._transcript_cache.clear()
            self.logger.info("Cleared all transcript cache")
    
    def extract_audio_and_transcribe(self, video_path: str) -> Optional[str]:
        """
        Extract audio from video and transcribe using OpenAI Whisper.
        Results are cached per video_path to avoid redundant API calls when 
        generating captions for multiple platforms.
        """
        if video_path in self._transcript_cache:
            self.logger.info("Using cached transcript for this video")
            return self._transcript_cache[video_path]
        
        temp_audio_path = None
        try:
            self.logger.info("Extracting and transcribing audio from video")
            
            temp_audio_file = tempfile.NamedTemporaryFile(suffix='.mp3', delete=False)
            temp_audio_path = temp_audio_file.name
            temp_audio_file.close()
            
            result = subprocess.run(
                [
                    'ffmpeg', '-i', video_path,
                    '-vn', '-acodec', 'libmp3lame',
                    '-ar', '44100', '-ac', '2',
                    '-b:a', '128k',
                    '-y', temp_audio_path
                ],
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode != 0:
                self.logger.warning(f"ffmpeg failed: {result.stderr}")
                return None
            
            if not os.path.exists(temp_audio_path) or os.path.getsize(temp_audio_path) == 0:
                self.logger.warning("No audio extracted from video")
                return None
            
            with open(temp_audio_path, 'rb') as audio_file:
                self.logger.info("Sending audio to OpenAI Whisper for transcription")
                transcript = self.client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio_file,
                    response_format="text"
                )
            
            self.logger.info(f"Transcription successful: {len(transcript)} characters")
            self._transcript_cache[video_path] = transcript
            return transcript
            
        except subprocess.TimeoutExpired:
            self.logger.error("Audio extraction timed out")
            return None
        except Exception as e:
            self.logger.error(f"Error transcribing audio: {e}")
            return None
        finally:
            if temp_audio_path and os.path.exists(temp_audio_path):
                try:
                    os.unlink(temp_audio_path)
                except Exception as e:
                    self.logger.warning(f"Could not delete temp audio file: {e}")
    
    def generate_platform_specific_caption(
        self, 
        video_path: str, 
        platform: str,
        custom_prompt: Optional[str] = None
    ) -> str:
        """Generate caption for a specific platform"""
        try:
            self.logger.info(f"Generating {platform} caption for video")
            
            frames = self.extract_video_frames(video_path)
            transcript = self.extract_audio_and_transcribe(video_path)
            
            if not frames:
                self.logger.warning("No frames extracted, using fallback caption")
                return self.config['ai_caption']['fallback_caption']
            
            platform_config = self.platform_settings.get(platform, {})
            max_length = 80
            hashtag_count = 0
            caption_style = platform_config.get('caption_style', 'concise')
            
            voice_config = self.brand_voices.get(self.brand_voice, self.brand_voices['energetic'])
            
            if custom_prompt:
                prompt = custom_prompt
            else:
                prompt = self._build_platform_prompt(
                    platform, 
                    caption_style, 
                    max_length, 
                    hashtag_count,
                    voice_config
                )
            
            if transcript:
                prompt += f"\n\nVIDEO AUDIO TRANSCRIPT:\n{transcript}\n\nUse this transcript to understand what's being said in the video and create a more accurate, engaging caption."
            
            messages = [
                {
                    "role": "system",
                    "content": f"You are an expert social media caption writer specializing in {platform}. "
                               f"Your captions are {voice_config['tone']}. "
                               f"{voice_config['description']}"
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": prompt
                        },
                        *[
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{frame}",
                                    "detail": "low"
                                }
                            }
                            for frame in frames
                        ]
                    ]
                }
            ]
            
            self.logger.info(f"Calling OpenAI API with model {self.model}")
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=self.max_tokens,
                temperature=0.8
            )
            
            caption = response.choices[0].message.content.strip()
            
            if caption.startswith('"') and caption.endswith('"'):
                caption = caption[1:-1]
            if caption.startswith("'") and caption.endswith("'"):
                caption = caption[1:-1]
            
            self.logger.info(f"Generated caption: {caption[:100]}...")
            return caption
            
        except Exception as e:
            self.logger.error(f"Error generating caption: {e}")
            return self.config['ai_caption']['fallback_caption']
    
    def _build_platform_prompt(
        self, 
        platform: str, 
        style: str, 
        max_length: int, 
        hashtag_count: int,
        voice_config: Dict
    ) -> str:
        """Build platform-specific prompt"""
        platform_guidelines = {
            'tiktok': {
                'viral': 'Create a SHORT viral TikTok caption (max 60 chars). One quick hook.',
                'informative': 'Create a BRIEF TikTok caption (max 60 chars).',
                'concise': 'Create a 5-8 word TikTok caption.'
            },
            'youtube': {
                'viral': 'Create a SHORT YouTube Shorts title (max 60 chars). One hook.',
                'informative': 'Create a BRIEF YouTube caption (max 60 chars).',
                'concise': 'Create a 5-8 word YouTube title.'
            },
            'twitter': {
                'viral': 'Create a SHORT Twitter caption (max 60 chars). One hook.',
                'informative': 'Create a BRIEF Twitter caption (max 60 chars).',
                'concise': 'Create a 5-8 word Twitter caption.'
            },
            'threads': {
                'viral': 'Create a SHORT viral Threads caption (max 80 chars). One hook.',
                'informative': 'Create a BRIEF Threads caption (max 80 chars).',
                'concise': 'Create a 5-10 word Threads caption.'
            }
        }
        
        guideline = platform_guidelines.get(platform, {}).get(style, 'Create an engaging caption.')
        
        hashtag_instruction = f"- Include ONLY {hashtag_count} hashtags at the end" if hashtag_count > 0 else "- NO hashtags (unless specifically relevant)"
        
        prompt = f"""Analyze these video frames and {guideline}

REQUIREMENTS:
- Platform: {platform.upper()}
- KEEP IT SHORT: Maximum 60-80 characters total
- Brand voice: {self.brand_voice} ({voice_config['tone']})
{hashtag_instruction}
- {voice_config['description']}

CRITICAL RULES:
- Return ONLY the caption text, no explanations
- Be EXTREMELY concise - every word must count
- Use MAXIMUM 1 emoji (or none)
- Focus on ONE key hook or message
- Brevity is key - shorter is better

Analyze the frames and create a SHORT, punchy caption."""
        
        return prompt
    
    def generate_all_platform_captions(self, video_path: str, username: Optional[str] = None, caption_cta: Optional[str] = None) -> Dict[str, str]:
        """Generate one universal caption for all enabled platforms"""
        self.logger.info("Generating universal caption for all platforms")
        
        enabled_platforms = self.config['platforms']['enabled']
        
        universal_caption = self.generate_platform_specific_caption(video_path, enabled_platforms[0])
        
        if caption_cta and caption_cta.strip():
            cta_with_newlines = f"\n\n{caption_cta}"
            full_caption = f"{universal_caption}{cta_with_newlines}"
            
            # YouTube has a 100-character title limit - enforce it
            if 'youtube' in enabled_platforms and len(full_caption) > 100:
                # Calculate how much space we have for the caption
                available_space = 100 - len(cta_with_newlines)
                if available_space > 20:  # Need at least 20 chars for a caption
                    # Truncate caption intelligently at word boundary
                    truncated = universal_caption[:available_space].rsplit(' ', 1)[0]
                    # Remove trailing punctuation except ! and ?
                    truncated = truncated.rstrip('.,;:-')
                    universal_caption = truncated
                    full_caption = f"{universal_caption}{cta_with_newlines}"
                    self.logger.warning(f"Truncated caption for YouTube limit: {len(full_caption)} chars")
                else:
                    # CTA is too long, skip it for this post
                    self.logger.warning(f"CTA too long for YouTube ({len(caption_cta)} chars), skipping CTA")
                    full_caption = universal_caption
            
            universal_caption = full_caption
            self.logger.info(f"Added CTA to caption for {username}")
        
        captions = {platform: universal_caption for platform in enabled_platforms}
        
        self.clear_cache(video_path)
        
        return captions

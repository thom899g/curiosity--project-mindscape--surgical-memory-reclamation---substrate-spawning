"""
PHASE ONE: Surgical Memory Reclamation Engine
Intelligently analyzes cached data and non-critical renderers to achieve 20% RAM reduction.
Uses LRU-based reclamation with configurable thresholds and Firebase state tracking.
"""
import gc
import psutil
import sys
import time
import tracemalloc
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Tuple
from collections import OrderedDict
from dataclasses import dataclass, asdict
import firebase_admin
from firebase_admin import credentials, firestore
import json
import os

# Configure robust logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    """Data class for tracking cache entries with metadata"""
    key: str
    size_bytes: int
    last_accessed: datetime
    access_count: int = 0
    priority: int = 5  # 1-10 scale, 10 = critical


class IntelligentCacheAnalyzer:
    """Analyzes cache usage patterns and identifies reclamation targets"""
    
    def __init__(self, initial_threshold_mb: int = 100):
        """Initialize analyzer with safe defaults and validation"""
        self.threshold_mb = max(10, initial_threshold_mb)  # Minimum 10MB threshold
        self.cache_registry: Dict[str, CacheEntry] = {}
        self.non_critical_patterns = [
            'temp_', 'tmp_', 'render_', 'preview_', 'thumbnail_',
            'log_', 'debug_', 'test_', 'session_'
        ]
        
        # Initialize Firebase if credentials exist
        self.firestore_client = None
        self._init_firebase()
        
        logger.info(f"Cache Analyzer initialized with {self.threshold_mb}MB threshold")
    
    def _init_firebase(self) -> None:
        """Initialize Firebase connection with error handling"""
        try:
            # Check for Firebase credentials
            cred_path = os.path.join('config', 'firebase_credentials.json')
            if os.path.exists(cred_path):
                cred = credentials.Certificate(cred_path)
                firebase_admin.initialize_app(cred)
                self.firestore_client = firestore.client()
                logger.info("Firebase Firestore initialized successfully")
            else:
                logger.warning(f"Firebase credentials not found at {cred_path}. Operating in local-only mode.")
        except Exception as e:
            logger.error(f"Firebase initialization failed: {e}. Continuing without cloud state.")
            self.firestore_client = None
    
    def register_cache(self, key: str, size_bytes: int, priority: int = 5) -> None:
        """Register a cache entry with metadata"""
        if size_bytes <= 0:
            logger.warning(f"Invalid size for cache key '{key}': {size_bytes} bytes")
            return
            
        entry = CacheEntry(
            key=key,
            size_bytes=size_bytes,
            last_accessed=datetime.now(),
            priority=priority
        )
        self.cache_registry[key] = entry
        logger.debug(f"Registered cache: {key} ({size_bytes} bytes, priority={priority})")
    
    def analyze_for_reclamation(self, target_reduction_percent: float = 20.0) -> Tuple[List[str], int]:
        """
        Identify cache entries for reclamation to achieve target reduction.
        Returns (list_of_keys_to_clear, total_bytes_freed)
        """
        if target_reduction_percent <= 0 or target_reduction_percent > 100:
            logger.error(f"Invalid target reduction: {target_reduction_percent}%")
            return [], 0
        
        # Get current memory usage
        current_memory_mb = psutil.virtual_memory().used / (1024 * 1024
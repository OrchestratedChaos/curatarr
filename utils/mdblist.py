# curatarr
# Copyright (C) 2026 OrchestratedChaos
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""
MDBList API client for Curatarr.
Handles exporting recommendations to MDBList.
"""

import logging
from typing import Any, Dict, List, Optional

from .api_client import BaseAPIClient

logger = logging.getLogger("curatarr")

# Backwards compatibility exports (now defined on class)
MDBLIST_RATE_LIMIT_DELAY = 0.1
MDBLIST_REQUEST_TIMEOUT = 30

# GET /lists/{id}/items returns at most 1,000 items per page; the page cap
# only guards against a server that never stops saying has_more.
MDBLIST_ITEMS_PAGE_SIZE = 1000
MDBLIST_MAX_ITEM_PAGES = 100

# API base URL
MDBLIST_API_BASE = "https://api.mdblist.com"


class MDBListAPIError(Exception):
    """Raised when MDBList API request fails."""

    pass


class MDBListClient(BaseAPIClient):
    """
    MDBList API client for exporting recommendations.

    Uses API key authentication via query parameter.
    """

    api_name = "MDBList"
    exception_class = MDBListAPIError
    rate_limit_delay = 0.1
    request_timeout = 30

    def __init__(self, api_key: str):
        """
        Initialize MDBList client.

        Args:
            api_key: MDBList API key
        """
        super().__init__()
        self.api_key = api_key
        self._lists_cache: Optional[List[Dict]] = None

    def _get_headers(self) -> Dict[str, str]:
        """MDBList doesn't require auth headers (uses query param)."""
        return {}

    def _make_request(
        self, method: str, endpoint: str, data: Optional[Dict] = None, params: Optional[Dict] = None
    ) -> Any:
        """Make an API request to MDBList with API key in query params."""
        url = f"{MDBLIST_API_BASE}/{endpoint}"

        # Add API key to params
        if params is None:
            params = {}
        params["apikey"] = self.api_key

        return self._make_request_to_url(method, url, data, params)

    def test_connection(self) -> bool:
        """
        Test connection to MDBList API.

        Returns:
            True if connection successful

        Raises:
            MDBListAPIError: If connection fails
        """
        # Get user's lists to verify API key works
        result = self._make_request("GET", "lists/user")
        if result is not None:
            logger.debug("Connected to MDBList API")
            return True
        return False

    def get_lists(self) -> List[Dict]:
        """
        Get all user's lists.

        Returns:
            List of list dictionaries with 'id', 'name', 'slug'
        """
        if self._lists_cache is None:
            self._lists_cache = self._make_request("GET", "lists/user") or []
        return self._lists_cache

    def get_list_by_name(self, name: str) -> Optional[Dict]:
        """
        Find a list by name.

        Args:
            name: List name to find

        Returns:
            List dict if found, None otherwise
        """
        lists = self.get_lists()
        for lst in lists:
            if lst.get("name", "").lower() == name.lower():
                return lst
        return None

    def create_list(self, name: str) -> Dict:
        """
        Create a new static list.

        Args:
            name: List name

        Returns:
            Created list data with 'id', 'name', 'slug', 'url'

        Raises:
            MDBListAPIError: If creation fails
        """
        result = self._make_request("POST", "lists/user/add", data={"name": name})
        # Invalidate cache
        self._lists_cache = None
        return result

    def get_or_create_list(self, name: str) -> Dict:
        """
        Get existing list or create new one.

        Args:
            name: List name

        Returns:
            List data with 'id', 'name', 'slug'
        """
        existing = self.get_list_by_name(name)
        if existing:
            return existing
        return self.create_list(name)

    def add_items(self, list_id: int, movies: Optional[List[int]] = None, shows: Optional[List[int]] = None) -> Dict:
        """
        Add items to a list.

        Args:
            list_id: MDBList list ID
            movies: List of TMDB movie IDs
            shows: List of TMDB show IDs

        Returns:
            Result with 'added', 'existing', 'not_found' counts

        Raises:
            MDBListAPIError: If add fails
        """
        data = {}
        if movies:
            data["movies"] = [{"tmdb": tmdb_id} for tmdb_id in movies]
        if shows:
            data["shows"] = [{"tmdb": tmdb_id} for tmdb_id in shows]

        if not data:
            return {"added": 0, "existing": 0, "not_found": 0}

        return self._make_request("POST", f"lists/{list_id}/items/add", data=data)

    def get_list_items(self, list_id: int) -> List[Dict]:
        """
        Get every item currently in a list, across pages.

        GET /lists/{id}/items returns a dict, {"movies": [...], "shows":
        [...], "pagination": {"offset", "limit", "total", "has_more"}}, with
        at most 1,000 items per page. A bare list of items (older responses)
        is also accepted.

        Args:
            list_id: MDBList list ID

        Returns:
            Flat list of item dicts, each with a 'mediatype' of 'movie' or
            'show' (filled in from the key it came under if the item lacks it)
        """
        items: List[Dict] = []
        offset = 0
        for _ in range(MDBLIST_MAX_ITEM_PAGES):
            response = self._make_request(
                "GET", f"lists/{list_id}/items", params={"offset": offset} if offset else None
            )
            page: List[Dict] = []
            has_more = False
            if isinstance(response, dict):
                for key, default_type in (("movies", "movie"), ("shows", "show")):
                    for item in response.get(key) or []:
                        if isinstance(item, dict):
                            page.append({"mediatype": default_type, **item})
                pagination = response.get("pagination")
                if isinstance(pagination, dict):
                    has_more = bool(pagination.get("has_more"))
                else:
                    # No pagination block: assume more only after a full page
                    has_more = len(page) >= MDBLIST_ITEMS_PAGE_SIZE
            elif isinstance(response, list):
                page = [item for item in response if isinstance(item, dict)]
            items.extend(page)
            if not page or not has_more:
                break
            offset += len(page)
        return items

    def clear_list(self, list_id: int) -> bool:
        """
        Remove all items from a list.

        Args:
            list_id: MDBList list ID

        Returns:
            True if successful
        """
        items = self.get_list_items(list_id)
        if not items:
            return True

        # Build removal data (items are identified by IMDb ID, falling back
        # to the TMDB ID MDBList reports under 'ids')
        movies = []
        shows = []
        for item in items:
            raw_ids = item.get("ids")
            ids: Dict = raw_ids if isinstance(raw_ids, dict) else {}
            if item.get("imdb_id"):
                ref = {"imdb": item["imdb_id"]}
            elif ids.get("tmdb"):
                ref = {"tmdb": ids["tmdb"]}
            else:
                continue
            if item.get("mediatype") == "movie":
                movies.append(ref)
            else:
                shows.append(ref)

        if movies or shows:
            data = {}
            if movies:
                data["movies"] = movies
            if shows:
                data["shows"] = shows
            self._make_request("POST", f"lists/{list_id}/items/remove", data=data)

        return True

        # Build removal data
        movies = []
        shows = []
        for item in items:
            if item.get("mediatype") == "movie":
                if item.get("imdb_id"):
                    movies.append({"imdb": item["imdb_id"]})
            else:
                if item.get("imdb_id"):
                    shows.append({"imdb": item["imdb_id"]})

        if movies or shows:
            data = {}
            if movies:
                data["movies"] = movies
            if shows:
                data["shows"] = shows
            self._make_request("POST", f"lists/{list_id}/items/remove", data=data)

        return True


def create_mdblist_client(config: Dict) -> Optional[MDBListClient]:
    """
    Create an MDBList client from config.

    Args:
        config: Full config dict containing 'mdblist' section

    Returns:
        MDBListClient if configured and enabled, None otherwise
    """
    mdblist_config = config.get("mdblist", {})

    if not mdblist_config.get("enabled", False):
        return None

    api_key = mdblist_config.get("api_key")

    if not api_key or api_key == "YOUR_MDBLIST_API_KEY":
        return None

    return MDBListClient(api_key)

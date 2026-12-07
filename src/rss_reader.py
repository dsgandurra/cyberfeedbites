# CyberFeedBites – Lightweight Cybersecurity RSS Reader
# Copyright (C) 2024–2026 Daniele Sgandurra
#
# This file is part of CyberFeedBites.
#
# CyberFeedBites is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# CyberFeedBites is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import asyncio
import hashlib
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
import feedparser
import keyring

from .config import (
    AUTHOR_KEY,
    BODY_KEY,
    CACHE_FOLDER,
    CACHE_MAX_AGE_SECONDS,
    CATEGORY_KEY,
    CHANNEL_IMAGE_KEY,
    DEFAULT_REQUEST_HEADERS,
    DESCRIPTION_KEY,
    FEED_TITLE_KEY,
    FEED_URL_KEY,
    HREF_KEY,
    HTTP_REQUEST_TIMEOUT,
    ICON_KEY,
    ICON_URL_KEY,
    ID_KEY,
    IMAGE_KEY,
    KEYRING_ADDRESS,
    LINK_KEY,
    LOGO_KEY,
    MAX_CONCURRENT_TASKS,
    MAX_LENGTH_DESCRIPTION,
    OUTLINE_KEY,
    PUBLISHED_DATE_KEY,
    SKIPPED_REASON,
    STALE_DAYS_THRESHOLD,
    TAGS_KEY,
    TERM_KEY,
    TEXT_KEY,
    TITLE_KEY,
    UPDATED_KEY,
    UPDATED_PARSED_KEY,
    URL_KEY,
    XMLURL_KEY,
)
from .utils import (
    clean_articles,
    format_title_for_print,
    get_description,
    get_published_date,
    normalise_text,
)


@dataclass
class FeedOptions:
    start_date: datetime
    end_date: datetime
    max_articles: int | None
    max_length_description: int
    use_cache: bool
    validate_cache: bool
    print_rss_processing_status: bool
    feed_rules: dict

def process_rss_feed(opml_filename: str, options: FeedOptions):
    """Handles the RSS feed processing asynchronously via run_feeds."""
    try:
        feeds, icon_map, opml_text, opml_title, opml_category = read_opml(opml_filename)
    except FileNotFoundError as e:
        raise FileNotFoundError(f"The OPML file '{opml_filename}' does not exist.") from e
    except ET.ParseError as e:
        msg = f"The OPML file '{opml_filename}' is not well-formed XML: {e}"
        raise ET.ParseError(msg) from e
    except Exception as e:
        raise RuntimeError(f"Error reading OPML file '{opml_filename}': {e}") from e
  
    validate_feed_rule_names(feeds, options.feed_rules)

    all_entries, skipped_entries, errors = asyncio.run(
        process_all_feeds(feeds, options)
    )
    
    return all_entries, skipped_entries, icon_map, opml_text, opml_title, opml_category, errors

def resolve_vars_opml(url):
    matches = re.findall(r"\$\{([^}]+)\}", url or "")

    for var in matches:
        value = keyring.get_password(f"{var}@{KEYRING_ADDRESS}", var)

        if value:
            url = url.replace(f"${{{var}}}", value)
        else:
            print(f"Error retrieving {var} from keyring")

    return url

def read_opml(file_path):
    """Reads OPML file and extracts feed URLs and icons."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"The OPML file at {file_path} does not exist.")
    
    tree = ET.parse(file_path)
    root = tree.getroot()
    body = root.find(BODY_KEY)
    top_outline = body.find(OUTLINE_KEY) if body is not None else None
    opml_text = top_outline.attrib.get(TEXT_KEY) if top_outline is not None else None
    opml_title = top_outline.attrib.get(TITLE_KEY) if top_outline is not None else None
    opml_category = top_outline.attrib.get(CATEGORY_KEY) if top_outline is not None else None
    
    feeds = []
    icon_map = {}
    
    for outline in root.findall('.//outline[@xmlUrl]'):
        text = outline.attrib.get(TEXT_KEY)
        original_url = outline.attrib.get(XMLURL_KEY)
        resolved_url = resolve_vars_opml(original_url)
        icon = outline.attrib.get(ICON_URL_KEY)
        feeds.append((text, resolved_url, original_url))
        
        if text and icon:
            icon_map[text] = icon
    
    return feeds, icon_map, opml_text, opml_title, opml_category

def clean_feed_content(content):
    text = content.decode('utf-8', errors='ignore')
    
    # Replace tabs with spaces (to avoid hidden tab issues)
    text = text.replace('\t', ' ')
    
    # Remove ASCII control characters except \n and \r (valid in XML)
    text = re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F]', '', text)
    
    # Remove illegal unicode characters in XML 1.0
    text = re.sub(r'[\uFFFE\uFFFF\uD800-\uDFFF]', '', text)
    
    # Replace bare & not followed by valid entities with &amp;
    text = re.sub(r'&(?!amp;|lt;|gt;|apos;|quot;)', '&amp;', text)
    
    # Optionally normalise line endings
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    
    return text.encode('utf-8')

def validate_feed_rule_names(feeds, feed_rules):
    """Validate feed names configured in feed rules against OPML feeds."""

    opml_feed_names = [
        text.strip().lower()
        for text, url, original_url in feeds
        if text
    ]

    configured_feed_names = feed_rules.get("feeds", {})
    configured_feed_names_normalised = {
        name.strip().lower()
        for name in configured_feed_names
    }

    for configured_name in configured_feed_names:
        normalised_name = configured_name.strip().lower()

        if normalised_name not in opml_feed_names:
            print(
                f"WARNING: Feed '{configured_name}' is configured in "
                "feed_rules.yaml but was not found in the OPML file."
            )

    duplicate_names = {
        name
        for name in opml_feed_names
        if opml_feed_names.count(name) > 1
    }

    for duplicate_name in duplicate_names:
        if duplicate_name in configured_feed_names_normalised:
            raise ValueError(
                f"Duplicate OPML feed name '{duplicate_name}' has "
                "feed-specific rules configured."
            )

def get_feed_rule_field_value(entry, field):
    """Get an article field value for feed rule evaluation."""

    if field == "title":
        return entry.get(TITLE_KEY, "")

    if field == "link":
        return entry.get(LINK_KEY, "")

    if field == "description":
        return entry.get(DESCRIPTION_KEY, "")

    if field == "author":
        return entry.get(AUTHOR_KEY, "")

    if field == "tags":
        tags = entry.get(TAGS_KEY, [])

        return [
            tag.get(TERM_KEY, "")
            for tag in tags
            if isinstance(tag, dict)
        ]

    return ""

def evaluate_feed_rule(entry, rule):
    """Check whether an article matches a feed filtering rule."""

    field_value = get_feed_rule_field_value(entry, rule["field"])
    expected_value = rule["value"].strip().lower()

    if isinstance(field_value, list):
        field_value = " ".join(str(value) for value in field_value)

    field_value = str(field_value or "").strip().lower()

    if rule["operator"] == "contains":
        return expected_value in field_value

    if rule["operator"] == "starts_with":
        return field_value.startswith(expected_value)

    if rule["operator"] == "has_term":
        terms = re.findall(r"\w+", field_value)
        expected_terms = re.findall(r"\w+", expected_value)
        return bool(expected_terms) and all(
            term in terms for term in expected_terms
        )

    return False

def get_applicable_feed_rules(feed_title, feed_rules):
    """Return global and feed-specific ignore rules."""

    global_rules = feed_rules.get("global", {}).get("ignore", [])

    feeds_rules = feed_rules.get("feeds", {})
    normalised_feed_title = feed_title.strip().lower()

    feed_specific_rules = []

    for configured_feed_name, configured_rules in feeds_rules.items():
        if configured_feed_name.strip().lower() == normalised_feed_title:
            feed_specific_rules = configured_rules.get("ignore", [])
            break

    return global_rules + feed_specific_rules

def find_matching_feed_rule(entry, rules):
    """Return the first matching ignore rule, if any."""

    for rule in rules:
        if evaluate_feed_rule(entry, rule):
            return rule

    return None

def process_feed_entries(
    feed,
    feedtitle,
    feed_url,
    start_date,
    end_date,
    max_articles,
    max_length_description,
    feed_rules
):
    applicable_feed_rules = get_applicable_feed_rules(
        feedtitle,
        feed_rules
    )

    # Channel last updated date
    channel_updated = feed.feed.get(UPDATED_PARSED_KEY)
    if channel_updated:
        channel_updated_date = datetime(*channel_updated[:6], tzinfo=timezone.utc)
        if channel_updated_date < start_date:
            return [], []

    # Channel image
    image_info = feed.feed.get(IMAGE_KEY) or feed.feed.get(ICON_KEY) or feed.feed.get(LOGO_KEY) or {}
    channel_image = None
    if isinstance(image_info, dict):
        channel_image = image_info.get(HREF_KEY) or image_info.get(URL_KEY)
    elif isinstance(image_info, str):
        channel_image = image_info

    recent_articles = []
    skipped_articles = []

    feed_rule_skip_counts = Counter()

    for entry in feed.entries:
        published_date = get_published_date(entry, fallback_to_now=False)
        if not published_date or not (start_date <= published_date <= end_date):
            continue

        matching_rule = find_matching_feed_rule(
            entry,
            applicable_feed_rules
        )

        if matching_rule:
            rule_name = matching_rule["name"]
            feed_rule_skip_counts[rule_name] += 1

            article_data = {
                FEED_URL_KEY: feed_url,
                TITLE_KEY: normalise_text(entry.get(TITLE_KEY, '')),
                LINK_KEY: entry.get(LINK_KEY, ''),
                DESCRIPTION_KEY: get_description(entry),
                AUTHOR_KEY: entry.get(AUTHOR_KEY, ''),
                TAGS_KEY: entry.get(TAGS_KEY, []),
                ID_KEY: entry.get(ID_KEY, ''),
                UPDATED_KEY: entry.get(UPDATED_KEY, ''),
                PUBLISHED_DATE_KEY: published_date,
                CHANNEL_IMAGE_KEY: channel_image,
                SKIPPED_REASON: f"Feed rule: {rule_name}"
            }
            skipped_articles.append(article_data)
            continue

        title = normalise_text(entry.get(TITLE_KEY, ''))
        description = get_description(entry)

        article_data = {
            FEED_URL_KEY: feed_url,
            TITLE_KEY: title,
            LINK_KEY: entry.get(LINK_KEY, ''),
            DESCRIPTION_KEY: description,
            AUTHOR_KEY: entry.get(AUTHOR_KEY, ''),
            TAGS_KEY: entry.get(TAGS_KEY, []),
            ID_KEY: entry.get(ID_KEY, ''),
            UPDATED_KEY: entry.get(UPDATED_KEY, ''),
            PUBLISHED_DATE_KEY: published_date,
            CHANNEL_IMAGE_KEY: channel_image
        }

        recent_articles.append(article_data)

    if max_articles is not None:
        recent_articles.sort(
            key=lambda article: article[PUBLISHED_DATE_KEY],
            reverse=True
        )
        recent_articles = recent_articles[:max_articles]

    if feed_rule_skip_counts:
        print(f"Feed rule matches for {feedtitle}:")

        for rule_name, count in sorted(feed_rule_skip_counts.items()):
            print(f"  {rule_name}: {count}")

    recent_articles_cleaned = clean_articles(recent_articles, max_length_description)
    skipped_articles_cleaned = clean_articles(skipped_articles, max_length_description)

    return recent_articles_cleaned, skipped_articles_cleaned

def handle_asyncio_exception(loop, context):
    msg = context.get("message", "")
    if "ProactorBasePipeTransport" in msg:
        return
    loop.default_exception_handler(context)

CACHE_DIR = Path(CACHE_FOLDER)
CACHE_DIR.mkdir(exist_ok=True)

async def fetch_feed_with_cache(
    session,
    feed_url,
    use_cache,
    validate_cache,
    max_age_seconds=CACHE_MAX_AGE_SECONDS,
    display_url=None
):
    """
    Fetches RSS feed content with optional caching and conditional HTTP requests.

    Flags:
    - use_cache: enable or disable cache usage.
    - validate_cache: check cached content using conditional HTTP requests.
    """
    cache_file = CACHE_DIR / (hashlib.md5(feed_url.encode()).hexdigest() + ".xml")
    meta_file = CACHE_DIR / (hashlib.md5(feed_url.encode()).hexdigest() + ".meta")

    headers = DEFAULT_REQUEST_HEADERS.copy()
    last_modified = None
    etag = None

    # Load metadata for conditional requests
    if use_cache and validate_cache and meta_file.exists():
        import json
        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f)
            last_modified = meta.get("last_modified")
            etag = meta.get("etag")

    # Use cached copy directly if validation is disabled
    if use_cache and not validate_cache and cache_file.exists():
        age = (datetime.now() - datetime.fromtimestamp(cache_file.stat().st_mtime)).seconds
        if age < max_age_seconds:
            with open(cache_file, "rb") as f:
                return f.read(), True, None

    # Add conditional headers if validation is enabled
    if use_cache and validate_cache:
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        if etag:
            headers["If-None-Match"] = etag

    try:
        async with session.get(feed_url, headers=headers) as response:
            if response.status == 304 and use_cache and cache_file.exists():
                with open(cache_file, "rb") as f:
                    return f.read(), True, response.status

            response.raise_for_status()
            content = await response.read()

            # Save cache
            if use_cache:
                with open(cache_file, "wb") as f:
                    f.write(content)

                # Save metadata for conditional requests
                if validate_cache:
                    meta = {
                        "last_modified": response.headers.get("Last-Modified"),
                        "etag": response.headers.get("ETag")
                    }
                    import json
                    with open(meta_file, "w", encoding="utf-8") as f:
                        json.dump(meta, f)

            return content, False, response.status

    except Exception as e:
        # Fallback to cache only if cache usage is enabled
        if use_cache and cache_file.exists():
            err_type = type(e).__name__
            detail = e.args[0] if e.args else ""
            print(f"Fetch failed for {display_url or feed_url} ({err_type}: {detail}); using cached copy.")
            with open(cache_file, "rb") as f:
                return f.read(), True, None
        raise e

async def retrieve_and_process_feed(session, feedtitle, feed_url, original_url, options: FeedOptions):
    """
    Splits retrieval (with caching) from processing, using unified FeedOptions.
    """
    try:
        # Step 1: Retrieval
        raw_content, is_cached, _ = await fetch_feed_with_cache(
            session,
            feed_url,
            options.use_cache,
            options.validate_cache,
            display_url=original_url
        )

        # Step 2: Cleaning + parsing
        cleaned_content = clean_feed_content(raw_content)
        feed = await asyncio.to_thread(feedparser.parse, cleaned_content)

        if feed.bozo:
            raise RuntimeError(f"Feed parsing error: {feed.bozo_exception}")

        # Step 3: Processing
        recent_articles, skipped_articles = await asyncio.to_thread(
            process_feed_entries,
            feed,
            feedtitle,
            original_url,
            options.start_date,
            options.end_date,
            options.max_articles,
            options.max_length_description,
            options.feed_rules
        )

        # Annotate with feed metadata
        for entry in recent_articles + skipped_articles:
            entry[FEED_TITLE_KEY] = feedtitle
            entry[FEED_URL_KEY] = original_url

        cached_str = " [CACHED]" if is_cached else ""
        if options.print_rss_processing_status:
            print(f"Processed {format_title_for_print(feedtitle)} {len(recent_articles)} article{'s' if len(recent_articles) != 1 else ''} \t [{len(skipped_articles)}]{cached_str}")

        return recent_articles, skipped_articles, None

    except Exception as e:
        print(f"Error retrieving/processing: {feedtitle} ({original_url}): {e}")
        return [], [], (feedtitle, original_url, e)


async def process_all_feeds(feeds, options: FeedOptions, max_concurrent=MAX_CONCURRENT_TASKS):
    semaphore = asyncio.Semaphore(max_concurrent)
    all_entries, skipped_entries, errors = [], [], []

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=HTTP_REQUEST_TIMEOUT),
        connector=aiohttp.TCPConnector()
    ) as session:

        async def handle_feed(feedtitle, feed_url, original_url):
            try:
                async with semaphore:
                    return await retrieve_and_process_feed(
                        session, feedtitle, feed_url, original_url, options
                    )
            except Exception as e:
                print(
                    f"Error retrieving/processing: "
                    f"{feedtitle} ({original_url}): {e}"
                )
                return [], [], (feedtitle, original_url, e)

        tasks = [
            handle_feed(title, url, original_url)
            for title, url, original_url in feeds
        ]
        results = await asyncio.gather(*tasks)

    for recent, skipped, error in results:
        all_entries.extend(recent)
        skipped_entries.extend(skipped)
        if error:
            errors.append(error)

    return all_entries, skipped_entries, errors

def check_rss_health(opml_filename: str):
    """
    Simple RSS health check: fetches feeds from OPML file,
    prints total items and the date/time of the most recent entry.
    Flags feeds as [STALE!] if the latest entry is older than STALE_DAYS_THRESHOLD.
    """
    try:
        feeds, icon_map, opml_text, opml_title, opml_category = read_opml(opml_filename)
    except FileNotFoundError as e:
        raise FileNotFoundError(f"The OPML file '{opml_filename}' does not exist.") from e
    except ET.ParseError as e:
        raise ET.ParseError(f"The OPML file '{opml_filename}' is not well-formed XML: {e}") from e

    print(f"Checking file {opml_filename}")
    now = datetime.now(timezone.utc)

    async def _check():
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=HTTP_REQUEST_TIMEOUT),
            connector=aiohttp.TCPConnector()
        ) as session:
            for title, url, original_url in feeds:
                try:
                    content, _, _ = await fetch_feed_with_cache(
                        session,
                        url,
                        use_cache=False,
                        validate_cache=False,
                        display_url=original_url
                    )
                    cleaned = clean_feed_content(content)
                    feed = feedparser.parse(cleaned)

                    total_items = len(feed.entries)
                    latest_entry = None
                    if total_items > 0:
                        latest_entry = max(
                            (get_published_date(e, fallback_to_now=False) for e in feed.entries if get_published_date(e, fallback_to_now=False)),
                            default=None
                        )

                    if latest_entry:
                        # Format: date + optional hour:minute
                        latest_str = latest_entry.strftime("%Y-%m-%d %H:%M")
                        # Check staleness
                        if (now - latest_entry).days > STALE_DAYS_THRESHOLD:
                            latest_str += " [STALE!]"
                    else:
                        latest_str = "N/A"

                    print(f"Processed {format_title_for_print(title):<40} {total_items} item{'s' if total_items != 1 else ''}  |  Last entry: {latest_str}")

                except Exception as e:
                    print(f"Error checking feed {title} ({original_url}): {e}")

    asyncio.run(_check())

def check_single_feed(feed_url: str, feed_title: str = None, use_cache: bool = False):
    """Fetch a single RSS feed and print titles with dates."""
    
    async def _fetch_and_print():
        import aiohttp

        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=HTTP_REQUEST_TIMEOUT),
            connector=aiohttp.TCPConnector()
        ) as session:
            raw_content, _, http_status = await fetch_feed_with_cache(
                session,
                feed_url,
                use_cache=use_cache,
                validate_cache=False
            )

        cleaned_content = clean_feed_content(raw_content)
        feed = await asyncio.to_thread(feedparser.parse, cleaned_content)

        if feed.bozo:
            print(f"Feed parsing error: {feed.bozo_exception}")
            return

        feed_title_resolved = feed_title or feed.feed.get('title', feed_url)
        now = datetime.now(timezone.utc)

        print("-" * 75)
        print(f"VALID FEED: {feed_url}")
        print(f"TYPE: {feed.version or 'Unknown'}")
        print(f"HTTP: {http_status if http_status is not None else 'N/A'}")
        print(f"ENTRIES: {len(feed.entries)}")
        print(f"XML WARNING: {feed.bozo_exception if feed.bozo else 'None'}")
        print("-" * 75)
        print(f"Checking feed: {format_title_for_print(feed_title_resolved)}")

        if not feed.entries:
            print("No entries found.")
            return

        for entry in feed.entries:
            published = get_published_date(entry, fallback_to_now=False)
            title = entry.get(TITLE_KEY, 'No Title')
            author = entry.get('author', 'N/A')
            link = entry.get(LINK_KEY, 'N/A')
            description = get_description(entry)
            if len(description) > MAX_LENGTH_DESCRIPTION:
                description = description[:MAX_LENGTH_DESCRIPTION].rstrip() + "..."

            tags = [
                tag.get('term', '')
                for tag in entry.get('tags', [])
                if tag.get('term')
            ]
            tags_str = ", ".join(tags) if tags else "N/A"

            if published:
                latest_str = published.strftime("%Y-%m-%d %H:%M")
                if (now - published).days > STALE_DAYS_THRESHOLD:
                    latest_str += " [STALE!]"
            else:
                latest_str = "N/A"

            print(f"{latest_str} | {title}")
            print(f"   AUTHOR: {author}")
            print(f"   TAGS: {tags_str}")
            print(f"   LINK: {link}")
            print(f"   DESCRIPTION: {description or 'N/A'}")

        feed_link = feed.feed.get(LINK_KEY)
        if not feed_link:
            # fallback: extract domain from feed URL
            from urllib.parse import urlparse
            parsed = urlparse(feed_url)
            feed_link = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else feed_url

        # Print OPML-style outline
        print(
            f'\n<outline type="rss" text="{feed_title_resolved}" '
            f'xmlUrl="{feed_url}" htmlUrl="{feed_link}" />'
        )

    asyncio.run(_fetch_and_print())
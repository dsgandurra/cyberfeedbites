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
import logging
import os
import re
import ssl
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse

import aiohttp
import feedparser
import keyring
import requests
import truststore
from requests.adapters import HTTPAdapter

from .config import (
    AUTHOR_KEY,
    BODY_KEY,
    CATEGORY_KEY,
    CHANNEL_IMAGE_KEY,
    DEFAULT_REQUEST_HEADERS,
    DESCRIPTION_KEY,
    ENCLOSURES_KEY,
    FEED_DOWNLOAD_CHUNK_SIZE,
    FEED_SEPARATOR,
    FEED_TITLE_KEY,
    FEED_URL_KEY,
    FRESHRSS_API_PATH,
    FRESHRSS_ARTICLES_LIMIT,
    FRESHRSS_HOST_KEY,
    FRESHRSS_ID_KEY,
    FRESHRSS_LOGIN_PATH,
    FRESHRSS_READING_LIST_PATH,
    FRESHRSS_TOKEN_API_KEY,
    FRESHRSS_USERNAME_KEY,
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
    MAX_FEED_SIZE_BYTES,
    MAX_LENGTH_DESCRIPTION,
    OUTLINE_KEY,
    PUBLISHED_DATE_KEY,
    PUBLISHED_PARSED_KEY,
    SKIPPED_REASON,
    SOURCE_NAME_KEY,
    STALE_DAYS_THRESHOLD,
    TAGS_KEY,
    TERM_KEY,
    TEXT_KEY,
    TITLE_KEY,
    UPDATED_KEY,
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

logger = logging.getLogger(__name__)

@dataclass
class FeedOptions:
    start_date: datetime
    end_date: datetime
    max_articles: int | None
    max_length_description: int
    print_rss_processing_status: bool
    feed_rules: dict
    use_freshrss_api: bool

def process_rss_feed(opml_filename: str, options: FeedOptions):
    """Handles the RSS feed processing asynchronously via run_feeds."""

    try:
        (
            feeds,
            icon_map,
            opml_text,
            opml_title,
            opml_category,
            freshrss_ids,
        ) = read_opml(opml_filename)
        if options.use_freshrss_api:
            tree = ET.parse(opml_filename)
            root = tree.getroot()
            body = root.find(BODY_KEY)
            top_outline = body.find(OUTLINE_KEY) if body is not None else None

            if top_outline is None:
                raise ValueError("Missing OPML header configuration.")

            freshrss_token_api = resolve_vars_opml(
                top_outline.attrib.get(FRESHRSS_TOKEN_API_KEY)
            )
            freshrss_host = resolve_vars_opml(
                top_outline.attrib.get(FRESHRSS_HOST_KEY)
            )
            freshrss_username = resolve_vars_opml(
                top_outline.attrib.get(FRESHRSS_USERNAME_KEY)
            )

            if not all((freshrss_token_api, freshrss_host, freshrss_username)):
                raise ValueError("Incomplete FreshRSS API configuration.")

    except FileNotFoundError as e:
        raise FileNotFoundError(
            f"The OPML file '{opml_filename}' does not exist."
        ) from e
    except ET.ParseError as e:
        msg = f"The OPML file '{opml_filename}' is not well-formed XML: {e}"
        raise ET.ParseError(msg) from e
    except Exception as e:
        raise RuntimeError(
            f"Error reading OPML file '{opml_filename}': {e}"
        ) from e

    validate_feed_rule_names(feeds, options.feed_rules)

    if options.use_freshrss_api:
        all_entries, skipped_entries, errors = process_freshrss_api(
            feeds,
            freshrss_ids,
            options,
            freshrss_host,
            freshrss_username,
            freshrss_token_api,
        )
    else:
        all_entries, skipped_entries, errors = asyncio.run(
            process_all_feeds(feeds, options)
        )

    return (
        all_entries,
        skipped_entries,
        icon_map,
        opml_text,
        opml_title,
        opml_category,
        errors,
    )

def resolve_vars_opml(url):
    matches = re.findall(r"\$\{([^}]+)\}", url or "")

    for var in matches:
        value = keyring.get_password(f"{var}@{KEYRING_ADDRESS}", var)

        if value:
            url = url.replace(f"${{{var}}}", value)
        else:
            raise ValueError(
                f"Credential '{var}' not found in keyring."
            )

    return url

class TruststoreSSLAdapter(HTTPAdapter):
    """Use the Windows certificate store for HTTPS connections."""

    def __init__(self, *args, **kwargs):
        self.ssl_context = truststore.SSLContext(
            ssl.PROTOCOL_TLS_CLIENT
        )
        super().__init__(*args, **kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        kwargs["ssl_context"] = self.ssl_context
        return super().init_poolmanager(
            connections,
            maxsize,
            block=block,
            **kwargs,
        )

def authenticate_freshrss(host, username, password):
    """Authenticate against FreshRSS and return an authenticated session."""

    freshrss_url = f"{host.rstrip('/')}{FRESHRSS_API_PATH}"
    login_url = f"{freshrss_url}{FRESHRSS_LOGIN_PATH}"

    session = requests.Session()
    session.mount("https://", TruststoreSSLAdapter())

    response = session.post(
        login_url,
        data={
            "Email": username,
            "Passwd": password,
        },
        timeout=HTTP_REQUEST_TIMEOUT,
    )
    response.raise_for_status()

    auth = next(
        line.split("=", 1)[1]
        for line in response.text.splitlines()
        if line.startswith("Auth=")
    )

    session.headers.update({
        "Authorization": f"GoogleLogin auth={auth}"
    })

    return session, freshrss_url

def fetch_freshrss_articles(session, freshrss_url, start_date):
    """Retrieve articles from the FreshRSS aggregated reading list."""

    # Move the API start time one day backwards to avoid missing articles
    # published within the requested date range but crawled by FreshRSS
    # before its beginning, since the API's "ot" parameter filters by
    # crawl time rather than publication time.
    timestamp = int((start_date - timedelta(days=1)).timestamp())
    reading_list_url = f"{freshrss_url}{FRESHRSS_READING_LIST_PATH}"

    response = session.get(
        reading_list_url,
        params={
            "output": "json",
            "ot": timestamp,
            "n": FRESHRSS_ARTICLES_LIMIT,
        },
        timeout=HTTP_REQUEST_TIMEOUT,
    )
    response.raise_for_status()

    data = response.json()

    return data.get("items", []), data

def group_freshrss_articles_by_feed(articles):
    """Group FreshRSS articles by their originating feed."""

    feeds_by_id = defaultdict(list)

    for article in articles:
        origin = article.get("origin", {})
        stream_id = origin.get("streamId")

        if stream_id:
            feeds_by_id[stream_id].append(article)

    return feeds_by_id

def convert_freshrss_entry(article):
    """Convert a FreshRSS article into the format expected by CyberFeedBites."""

    published = article.get("published")

    converted_tags = [
        {TERM_KEY: category}
        for category in article.get("categories", [])
        if not category.startswith("user/-/")
    ]

    enclosure = article.get("enclosure", [])

    if isinstance(enclosure, dict):
        enclosure = [enclosure]

    converted_enclosures = [
        {
            "href": item.get("href", item.get("url", "")),
            "type": item.get("type", ""),
            "length": item.get("length", ""),
        }
        for item in enclosure
        if isinstance(item, dict)
    ]

    alternate = article.get("alternate", [])
    canonical = article.get("canonical", [])

    link = (
        alternate[0].get("href", "")
        if alternate
        else canonical[0].get("href", "")
        if canonical
        else ""
    )

    summary = article.get("summary", {})
    description = (
        summary.get("content", "")
        if isinstance(summary, dict)
        else summary
    )

    converted_entry = {
        TITLE_KEY: article.get("title", ""),
        LINK_KEY: link,
        DESCRIPTION_KEY: description,
        AUTHOR_KEY: article.get("author", ""),
        TAGS_KEY: converted_tags,
        ID_KEY: article.get("id", ""),
        ENCLOSURES_KEY: converted_enclosures,
        SOURCE_NAME_KEY: article.get("origin", {}).get("title", ""),
    }

    if published is not None:
        converted_entry[PUBLISHED_PARSED_KEY] = time.gmtime(published)

    return converted_entry

def convert_freshrss_feed(feed_articles):
    """Convert FreshRSS articles into a feed object compatible with feedparser."""

    converted_entries = [
        convert_freshrss_entry(article)
        for article in feed_articles
    ]

    return SimpleNamespace(
        feed={},
        entries=converted_entries,
    )

def process_freshrss_api(
    feeds,
    freshrss_ids,
    options,
    freshrss_host,
    freshrss_username,
    freshrss_token_api,
):
    """Process OPML feeds using FreshRSS API and traditional RSS retrieval."""

    # Separate feeds with and without FreshRSS IDs
    freshrss_feeds = [
        feed for feed in feeds
        if feed[0] in freshrss_ids.values()
    ]

    traditional_feeds = [
        feed for feed in feeds
        if feed[0] not in freshrss_ids.values()
    ]

    all_entries = []
    skipped_entries = []
    errors = []

    # Process FreshRSS feeds
    if freshrss_feeds:
        try:
            session, freshrss_url = authenticate_freshrss(
                freshrss_host,
                freshrss_username,
                freshrss_token_api,
            )

            articles, _ = fetch_freshrss_articles(
                session,
                freshrss_url,
                options.start_date,
            )

            feeds_by_id = group_freshrss_articles_by_feed(articles)

            for stream_id, feed_articles in feeds_by_id.items():

                freshrss_id = stream_id.removeprefix("feed/")

                if freshrss_id not in freshrss_ids:
                    continue

                feed_title = freshrss_ids[freshrss_id]

                original_url = next(
                    feed[2] for feed in freshrss_feeds
                    if feed[0] == feed_title
                )

                converted_feed = convert_freshrss_feed(feed_articles)

                recent, skipped = process_feed_entries(
                    converted_feed,
                    feed_title,
                    original_url,
                    options.start_date,
                    options.end_date,
                    options.max_articles,
                    options.max_length_description,
                    options.feed_rules,
                )


                # Annotate with feed metadata
                for entry in recent + skipped:
                    entry[FEED_TITLE_KEY] = feed_title
                    entry[FEED_URL_KEY] = original_url

                all_entries.extend(recent)
                skipped_entries.extend(skipped)

        except Exception as e:
            errors.append(("FreshRSS API", freshrss_host, e))
            logger.exception("Error retrieving/processing FreshRSS API")

    # Process feeds without FreshRSS IDs using traditional RSS
    if traditional_feeds:
        recent, skipped, traditional_errors = asyncio.run(
            process_all_feeds(traditional_feeds, options)
        )

        all_entries.extend(recent)
        skipped_entries.extend(skipped)
        errors.extend(traditional_errors)

    return all_entries, skipped_entries, errors

def read_opml(file_path):
    """Reads OPML file and extracts feed URLs, icons and FreshRSS credentials."""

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
    freshrss_ids = {}

    for outline in root.findall('.//outline[@xmlUrl]'):
        text = outline.attrib.get(TEXT_KEY)
        original_url = outline.attrib.get(XMLURL_KEY)
        resolved_url = resolve_vars_opml(original_url)
        icon = outline.attrib.get(ICON_URL_KEY)
        freshrss_id = outline.attrib.get(FRESHRSS_ID_KEY)

        feeds.append((text, resolved_url, original_url))

        if text and icon:
            icon_map[text] = icon

        if freshrss_id:
            freshrss_ids[freshrss_id] = text

    return (
        feeds,
        icon_map,
        opml_text,
        opml_title,
        opml_category,
        freshrss_ids,
    )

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
            logger.warning(
                "Feed '%s' is configured in feed_rules.yaml but was not found in the OPML file.",
                configured_name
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

        if not published_date:
            continue

        if not (start_date <= published_date <= end_date):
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
                SKIPPED_REASON: f"Feed rule: {rule_name}",
                SOURCE_NAME_KEY: entry.get(SOURCE_NAME_KEY, feedtitle),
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
            CHANNEL_IMAGE_KEY: channel_image,
            SOURCE_NAME_KEY: entry.get(SOURCE_NAME_KEY, feedtitle),
        }

        recent_articles.append(article_data)

    if max_articles is not None:
        recent_articles.sort(
            key=lambda article: article[PUBLISHED_DATE_KEY],
            reverse=True
        )
        recent_articles = recent_articles[:max_articles]

    if feed_rule_skip_counts:
        logger.info("Feed rule matches for %s:", feedtitle)

        for rule_name, count in sorted(feed_rule_skip_counts.items()):
            logger.info("  %s: %s", rule_name, count)

    recent_articles_cleaned = clean_articles(recent_articles, max_length_description)
    skipped_articles_cleaned = clean_articles(skipped_articles, max_length_description)

    return recent_articles_cleaned, skipped_articles_cleaned

def handle_asyncio_exception(loop, context):
    msg = context.get("message", "")
    if "ProactorBasePipeTransport" in msg:
        return
    loop.default_exception_handler(context)

async def download_feed_content(response):
    """
    Downloads feed content while enforcing the maximum allowed size.
    """
    content = bytearray()

    async for chunk in response.content.iter_chunked(FEED_DOWNLOAD_CHUNK_SIZE):
        content.extend(chunk)

        if len(content) > MAX_FEED_SIZE_BYTES:
            raise ValueError(
                f"Feed exceeds maximum allowed size of {MAX_FEED_SIZE_BYTES} bytes"
            )

    return bytes(content)

async def retrieve_and_process_feed(session, feedtitle, feed_url, original_url, options: FeedOptions):
    """
    Retrieves and processes an RSS/Atom feed.
    """
    try:
        # Step 1: Retrieval
        async with session.get(feed_url, headers=DEFAULT_REQUEST_HEADERS.copy()) as response:
            response.raise_for_status()
            raw_content = await download_feed_content(response)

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

        if options.print_rss_processing_status:
            logger.info(
                "Processed %s %s article%s \t [%s]",
                format_title_for_print(feedtitle),
                len(recent_articles),
                "s" if len(recent_articles) != 1 else "",
                len(skipped_articles)
            )

        return recent_articles, skipped_articles, None

    except Exception as e:
        logger.exception("Error retrieving/processing: %s (%s)", feedtitle, original_url)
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
            except Exception:
                logger.exception(
                    "Error retrieving/processing: %s (%s)",
                    feedtitle,
                    original_url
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
        feeds, _, _, _, _, _ = read_opml(opml_filename)
    except FileNotFoundError as e:
        raise FileNotFoundError(f"The OPML file '{opml_filename}' does not exist.") from e
    except ET.ParseError as e:
        raise ET.ParseError(f"The OPML file '{opml_filename}' is not well-formed XML: {e}") from e

    logger.info("Checking file %s", opml_filename)
    now = datetime.now(timezone.utc)

    async def _check():
        trace_config = aiohttp.TraceConfig()

        connection_stats = {
            "requests": 0,
            "connections_created": 0,
            "connections_reused": 0,
        }

        async def on_request_start(session, context, params):
            connection_stats["requests"] += 1

        async def on_connection_create_start(session, context, params):
            pass

        async def on_connection_create_end(session, context, params):
            connection_stats["connections_created"] += 1

        async def on_connection_reuseconn(session, context, params):
            connection_stats["connections_reused"] += 1

        trace_config.on_request_start.append(on_request_start)
        trace_config.on_connection_create_start.append(on_connection_create_start)
        trace_config.on_connection_create_end.append(on_connection_create_end)
        trace_config.on_connection_reuseconn.append(on_connection_reuseconn)

        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=HTTP_REQUEST_TIMEOUT),
            connector=aiohttp.TCPConnector(),
            trace_configs=[trace_config]
        ) as session:
            for title, url, original_url in feeds:
                try:
                    async with session.get(url, headers=DEFAULT_REQUEST_HEADERS.copy()) as response:
                        response.raise_for_status()
                        content = await download_feed_content(response)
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

                    logger.info(
                        "Processed %-40s %s item%s  |  Last entry: %s",
                        format_title_for_print(title),
                        total_items,
                        "s" if total_items != 1 else "",
                        latest_str
                    )

                except Exception as e:
                    logger.exception("Error checking feed %s (%s)", title, original_url)

    asyncio.run(_check())

def check_single_feed(feed_url: str, feed_title: str = None):
    """Fetch a single RSS feed and print titles with dates."""
    
    async def _fetch_and_print():
        
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=HTTP_REQUEST_TIMEOUT),
            connector=aiohttp.TCPConnector()
        ) as session, session.get(
            feed_url,
            headers=DEFAULT_REQUEST_HEADERS.copy()
        ) as response:
            response.raise_for_status()
            raw_content = await download_feed_content(response)
            http_status = response.status

        cleaned_content = clean_feed_content(raw_content)
        feed = await asyncio.to_thread(feedparser.parse, cleaned_content)

        if feed.bozo:
            logger.warning("Feed parsing error: %s", feed.bozo_exception)
            return

        feed_title_resolved = feed_title or feed.feed.get('title', feed_url)
        now = datetime.now(timezone.utc)

        logger.info("%s", FEED_SEPARATOR)
        logger.info("VALID FEED: %s", feed_url)
        logger.info("TYPE: %s", feed.version or "Unknown")
        logger.info("HTTP: %s", http_status if http_status is not None else "N/A")
        logger.info("ENTRIES: %s", len(feed.entries))
        logger.info("XML WARNING: %s", feed.bozo_exception if feed.bozo else "None")
        logger.info("%s", FEED_SEPARATOR)
        logger.info("Checking feed: %s", format_title_for_print(feed_title_resolved))

        if not feed.entries:
            logger.info("No entries found.")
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

            logger.info("%s | %s", latest_str, title)
            logger.info("   AUTHOR: %s", author)
            logger.info("   TAGS: %s", tags_str)
            logger.info("   LINK: %s", link)
            logger.info("   DESCRIPTION: %s", description or "N/A")

        feed_link = feed.feed.get(LINK_KEY)
        if not feed_link:
            # fallback: extract domain from feed URL
            parsed = urlparse(feed_url)
            feed_link = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else feed_url

        # Print OPML-style outline
        logger.info(
            '\n<outline type="rss" text="%s" xmlUrl="%s" htmlUrl="%s" />',
            feed_title_resolved,
            feed_url,
            feed_link
        )

    asyncio.run(_fetch_and_print())
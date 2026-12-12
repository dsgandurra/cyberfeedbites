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

import html
import logging
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import tldextract
import yaml
from bs4 import BeautifulSoup

from .config import (
    AUTHOR_KEY,
    CHANNEL_IMAGE_KEY,
    CONTENT_KEY,
    DESCRIPTION_KEY,
    FEED_URL_KEY,
    ID_KEY,
    LINK_KEY,
    MAX_LENGTH_CHANNEL_IMAGE,
    MAX_LENGTH_DESCRIPTION_PRINT,
    MAX_LENGTH_FEED_TITLE_PRINT,
    MAX_LENGTH_FEED_URL,
    MAX_LENGTH_LINK,
    MAX_LENGTH_SKIPPED_REASON,
    MAX_LENGTH_TITLE,
    PUBLISHED_DATE_KEY,
    PUBLISHED_PARSED_KEY,
    SKIPPED_REASON,
    SOURCE_NAME_KEY,
    SUMMARY_KEY,
    TAGS_KEY,
    TITLE_KEY,
    UPDATED_KEY,
    UPDATED_PARSED_KEY,
    USER_LOG_NAME,
)

logger = logging.getLogger(__name__)
user_logger = logging.getLogger(USER_LOG_NAME)
_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)

def normalise_text(text: str) -> str:
    if not text:
        return ""

    text = unicodedata.normalize("NFKC", text)

    text = "".join(
        c for c in text
        if unicodedata.category(c) != "Cf"
    )

    text = _WHITESPACE_RE.sub(" ", text)

    return text.strip()

def get_published_date(entry, fallback_to_now=False):
    parsed = entry.get(PUBLISHED_PARSED_KEY) or entry.get(UPDATED_PARSED_KEY)
    if parsed:
        try:
            return datetime(*parsed[:6], tzinfo=timezone.utc)
        except Exception:
            pass
    if fallback_to_now:
        return datetime.now(timezone.utc)
    return None

def html_to_plain_text(html_str):
    """Converts HTML to plain text using BeautifulSoup, only if input looks like HTML."""
    try:
        if not html_str:
            return ""

        if not isinstance(html_str, str):
            html_str = str(html_str)

        if not re.search(r'<[^>]+>', html_str):
            return html_str

        m = re.match(r'^([^<]*)<', html_str)
        if m and '{' in m.group(1) and '}' in m.group(1):
            html_str = html_str[m.end(1):]

        soup = BeautifulSoup(html_str, "html.parser")
        return soup.get_text()

    except Exception as e:
        logger.exception("Error converting HTML to plain text")
        return ""

def truncate_string(text, max_length):
    if not isinstance(text, str):
        return ""

    if not text:
        return ""

    if len(text) > max_length:
        return text[:max_length].rsplit(' ', 1)[0] + "..."

    return text

def extract_text(value):
    if value is None:
        return ""

    if isinstance(value, list) and value:
        value = value[0]

    if isinstance(value, dict):
        value = value.get('value', '')

    if not isinstance(value, str):
        value = str(value)

    return html_to_plain_text(value)

def get_description(entry):
    description = entry.get(DESCRIPTION_KEY)
    if not description:
        description = entry.get(SUMMARY_KEY)
    if not description:
        description = entry.get(CONTENT_KEY)

    text = extract_text(description)

    if not text:
        return ""

    text = normalise_text(text)
    return text

def truncate_description(text, max_length):
    return truncate_string(text or "", max_length)

def clean_articles(articles: list[dict], max_length_description: int) -> list[dict]:
    cleaned = []
    for article in articles:
        title = article.get(TITLE_KEY, '') or ''
        link = article.get(LINK_KEY, '') or ''
        description = article.get(DESCRIPTION_KEY, '') or ''
        skipped_reason = article.get(SKIPPED_REASON, None)
        published_date = article.get(PUBLISHED_DATE_KEY)
        feed_url = article.get(FEED_URL_KEY, '') or ''
        channel_image = article.get(CHANNEL_IMAGE_KEY, '') or ''
        author = article.get(AUTHOR_KEY, '') or ''
        tags = article.get(TAGS_KEY, [])
        entry_id = article.get(ID_KEY, '') or ''
        updated = article.get(UPDATED_KEY, '') or ''
        source_name = article.get(SOURCE_NAME_KEY, '') or ''

        cleaned_article = {
            TITLE_KEY: truncate_string(title.strip(), MAX_LENGTH_TITLE),
            LINK_KEY: truncate_string(link.strip(), MAX_LENGTH_LINK),
            DESCRIPTION_KEY: truncate_description(description.strip(), max_length_description),
            AUTHOR_KEY: author,
            TAGS_KEY: tags,
            ID_KEY: entry_id,
            UPDATED_KEY: updated,
            FEED_URL_KEY: truncate_string(feed_url.strip(), MAX_LENGTH_FEED_URL),
            CHANNEL_IMAGE_KEY: truncate_string(channel_image.strip(), MAX_LENGTH_CHANNEL_IMAGE),
            PUBLISHED_DATE_KEY: published_date,  # Keep unmodified
            SOURCE_NAME_KEY: source_name,
        }

        if skipped_reason is not None:
            cleaned_article[SKIPPED_REASON] = truncate_string(skipped_reason.strip(), MAX_LENGTH_SKIPPED_REASON)

        cleaned.append(cleaned_article)

    return cleaned

def sanitize_for_html(text):
    """Escapes text for safe HTML display and preserves line breaks."""
    text = html.escape(text)
    text = text.replace('\n', '<br>').replace('\r', '')
    return text

def get_website_name(url):
    try:
        ext = tldextract.extract(url)
        # domain + suffix forms the registered domain
        return ext.domain + '.' + ext.suffix
    except Exception as e:
        logger.exception("Error parsing URL %s", url)
        return "Unknown"

def print_feed_details(feedtitle, feed_url, recent_articles):
    user_logger.info("[%s] [%s]", feedtitle, feed_url)

    if recent_articles:
        for article in recent_articles:
            article = article.copy()
            article[DESCRIPTION_KEY] = truncate_string(
                article.get(DESCRIPTION_KEY, ""),
                MAX_LENGTH_DESCRIPTION_PRINT
            )
            article[TITLE_KEY] = truncate_string(
                article.get(TITLE_KEY, ""),
                MAX_LENGTH_FEED_TITLE_PRINT,
            )
            print_article(article)

def print_article(entry):
    title = html.unescape(entry.get(TITLE_KEY, ""))
    description = html.unescape(entry.get(DESCRIPTION_KEY, ""))

    if not entry.get(SKIPPED_REASON):
        user_logger.info("\t[%s] [%s] [%s]", title, description, entry[PUBLISHED_DATE_KEY])
    else:
        user_logger.info("\t[%s] [%s] [%s] [%s]", title, description, entry[PUBLISHED_DATE_KEY], entry[SKIPPED_REASON])

def format_title_for_print(title):
    if len(title) > MAX_LENGTH_FEED_TITLE_PRINT:
        return title[:MAX_LENGTH_FEED_TITLE_PRINT - 1] + '…'
    return title.ljust(MAX_LENGTH_FEED_TITLE_PRINT)

def load_yaml_config(
    path: Optional[str] = None,
    user_options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Load YAML config from 'path' and ensure all keys match allowed USER_OPTIONS.yaml_name.

    :param path: Path to YAML file.
    :param user_options: dict of UserOption objects (keys are macro names).
    :return: dict with YAML settings.
    """
    result: Dict[str, Any] = {}

    if not path:
        logger.info("No YAML path provided; using defaults.")
        return result

    expanded = os.path.expanduser(path)
    abspath = os.path.abspath(expanded)

    if not os.path.isfile(abspath):
        logger.warning("YAML file does not exist at: %s; using defaults.", abspath)
        return result

    try:
        with open(abspath, "r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh) or {}

        if not isinstance(loaded, dict):
            raise ValueError(f"Top-level structure in YAML must be a mapping/object: {abspath}")

        # --- Validation ---
        if user_options:
            valid_keys = {opt.yaml_name for opt in user_options.values() if opt.yaml_name}
            invalid_keys = [k for k in loaded.keys() if k not in valid_keys]
            if invalid_keys:
                raise ValueError(
                    f"Unrecognised YAML option(s): {', '.join(invalid_keys)}\n"
                    f"Valid options are: {', '.join(sorted(valid_keys))}"
                )

        result.update(loaded)

        return result

    except yaml.YAMLError as ye:
        raise ValueError(f"Failed to parse YAML file {abspath}: {ye}") from ye

def load_feed_rules(file_path):
    """Load and validate feed filtering rules from a YAML file."""

    allowed_fields = {"title", "link", "description", "author", "tags"}
    allowed_operators = {"contains", "starts_with", "has_term"}
    allowed_root_keys = {"global", "feeds"}
    required_rule_keys = {"name", "field", "operator", "value"}

    try:
        with open(file_path, "r", encoding="utf-8") as file:
            rules = yaml.safe_load(file)

    except FileNotFoundError:
        raise ValueError(f"Feed rules file not found: '{file_path}'")

    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML in feed rules file: {e}")

    if rules is None:
        rules = {}

    if not isinstance(rules, dict):
        raise ValueError("Feed rules YAML must contain a dictionary.")

    unknown_keys = set(rules) - allowed_root_keys
    if unknown_keys:
        raise ValueError(f"Unknown feed rules sections: {sorted(unknown_keys)}")

    global_rules = rules.get("global", {})
    feeds_rules = rules.get("feeds", {})

    if not isinstance(global_rules, dict):
        raise ValueError("'global' must be a dictionary.")

    if not isinstance(feeds_rules, dict):
        raise ValueError("'feeds' must be a dictionary.")

    if set(global_rules) - {"ignore"}:
        raise ValueError("The 'global' section only supports the 'ignore' key.")

    def validate_ignore_rules(ignore_rules, section_name):
        if not isinstance(ignore_rules, list):
            raise ValueError(f"'{section_name}.ignore' must be a list.")

        for index, rule in enumerate(ignore_rules):
            location = f"{section_name}.ignore[{index}]"

            if not isinstance(rule, dict):
                raise ValueError(f"{location} must be a dictionary.")

            missing_keys = required_rule_keys - set(rule)
            unknown_rule_keys = set(rule) - required_rule_keys

            if missing_keys:
                raise ValueError(
                    f"{location} is missing required keys: {sorted(missing_keys)}"
                )

            if unknown_rule_keys:
                raise ValueError(
                    f"{location} contains unknown keys: {sorted(unknown_rule_keys)}"
                )

            if not isinstance(rule["name"], str) or not rule["name"].strip():
                raise ValueError(f"{location}.name must be a non-empty string.")

            if rule["field"] not in allowed_fields:
                raise ValueError(
                    f"{location}: unsupported field '{rule['field']}'. "
                    f"Allowed fields: {sorted(allowed_fields)}"
                )

            if rule["operator"] not in allowed_operators:
                raise ValueError(
                    f"{location}: unsupported operator '{rule['operator']}'. "
                    f"Allowed operators: {sorted(allowed_operators)}"
                )

            if not isinstance(rule["value"], str) or not rule["value"]:
                raise ValueError(f"{location}.value must be a non-empty string.")

    validate_ignore_rules(
        global_rules.get("ignore", []),
        "global"
    )

    for feed_name, feed_rules in feeds_rules.items():
        if not isinstance(feed_name, str) or not feed_name.strip():
            raise ValueError("Feed names must be non-empty strings.")

        if not isinstance(feed_rules, dict):
            raise ValueError(f"Rules for feed '{feed_name}' must be a dictionary.")

        if set(feed_rules) - {"ignore"}:
            raise ValueError(
                f"Feed '{feed_name}' only supports the 'ignore' key."
            )

        validate_ignore_rules(
            feed_rules.get("ignore", []),
            f"feeds.{feed_name}"
        )

    return {
        "global": {
            "ignore": global_rules.get("ignore", [])
        },
        "feeds": feeds_rules
    }

def configure_console_encoding():
    """Configure console output encoding when supported."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def setup_logging():
    """Configure CyberFeedBites logging."""

    # Technical logging
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if not root_logger.handlers:
        technical_handler = logging.StreamHandler(sys.stderr)
        technical_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
            )
        )
        root_logger.addHandler(technical_handler)

    # User-facing logging
    user_logger = logging.getLogger(USER_LOG_NAME)
    user_logger.setLevel(logging.INFO)
    user_logger.propagate = False

    if not user_logger.handlers:
        user_handler = logging.StreamHandler(sys.stdout)
        user_handler.setFormatter(logging.Formatter("%(message)s"))
        user_logger.addHandler(user_handler)
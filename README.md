# CyberFeedBites: Lightweight Cybersecurity RSS Reader

CyberFeedBites is a lightweight Python tool that provides an overview of the latest cybersecurity news by aggregating multiple RSS feeds. It includes a curated, customisable OPML file containing cybersecurity news sources.

## Why CyberFeedBites?

CyberFeedBites is designed for scenarios where a lightweight, cybersecurity-focused RSS aggregator is needed. It runs locally, requires no server, and generates concise summaries without the overhead of user management, databases, or a full-featured RSS platform. For continuous background fetching, long-term archiving, or more extensive feed management, a dedicated platform such as FreshRSS is more suitable.

## Features

- Collects and processes cybersecurity news from various RSS feeds.  
- Includes a customisable OPML file with a list of curated cybersecurity RSS sources.  
- Can generate HTML, JSON and CSV reports with news titles, brief descriptions, and links to articles, sorted by date.
- Filters retrieved feed entries by a configurable publication date range.
- Supports configurable global and feed-specific article filtering rules based on title, link, description, author and tags.
- Supports case-insensitive matching with `contains`, `starts_with` and `has_term` operators.
- Supports quick RSS feed health checks without downloading all articles.
- Supports asynchronous HTTP fetching using `aiohttp` for improved performance.
- Supports optional article retrieval through the FreshRSS Google Reader API, while retaining traditional RSS retrieval as the default.

## Quick Start
CyberFeedBites is ready to use once dependencies are installed. To run it as is, follow these steps to fetch the latest 24-hour articles from the sources listed in the provided `cybersecnews-sources.opml` file and process the retrieved articles. By default, no output files are generated.

1. Clone the repository: `git clone https://github.com/dsgandurra/cyberfeedbites.git`
2. Install dependencies: `pip install -r cyberfeedbites/requirements.txt`
3. Run CyberFeedBites with default options: `python -m cyberfeedbites.src.main`

## Installation

1. Clone this repository:

    ```bash
    git clone https://github.com/dsgandurra/cyberfeedbites.git
    ```

2. Before running CyberFeedBites, it's recommended to use a virtual environment to keep your project's dependencies isolated. To do so, create and activate a virtual environment:

   On **Linux/macOS**:
   ```bash
   python3 -m venv myenv
   source myenv/bin/activate
   ```

   On **Windows**:
   ```bash
   python -m venv myenv
   .\myenv\Scripts\Activate.ps1
   ```
   
3. Install the required dependencies:

    ```bash
    pip install -r cyberfeedbites/requirements.txt
    ```

Dependencies are defined in requirements.txt.

## Usage

Run CyberFeedBites with optional parameters:

  ```bash
 python -m cyberfeedbites.src.main [-h]
    [--start START]
    [--end END]
    [--max-articles MAX_ARTICLES]
    [--opml-filename OPML_FILENAME]
    [--output-format [OUTPUT_FORMAT]]
    [--output-html-folder OUTPUT_HTML_FOLDER]
    [--output-csv-folder OUTPUT_CSV_FOLDER]
    [--output-json-folder OUTPUT_JSON_FOLDER]
    [--align-start-to-midnight ALIGN_START_TO_MIDNIGHT]
    [--align-end-to-midnight ALIGN_END_TO_MIDNIGHT]
    [--html-img HTML_IMG]
    [--max-length-description MAX_LENGTH_DESCRIPTION]
    [--print-retrieved PRINT_RETRIEVED]
    [--print-skipped PRINT_SKIPPED]
    [--order-by {date,title_date}]
    [--check-feeds CHECK_FEEDS]
    [--print-rss-processing-status PRINT_RSS_PROCESSING_STATUS]
    [--settings-yaml SETTINGS_YAML]
    [--single-feed-check FEED_URL]
    [--feed-rules-file FEED_RULES_FILE]
    [--use-freshrss-api USE_FRESHRSS_API]
    [--return-raw-json RETURN_RAW_JSON]
  ```

- `--start`: Start day offset (days ago) to look back from today. Default is `1`.
- `--end`: End day offset (days ago) to end looking back. Default is `0` (today).
- `--max-articles`: Maximum number of most recent articles to retrieve per feed. Default is `None` (no limit).
- `--opml-filename`: Path to the OPML file. Default is `data/rss_sources/cybersecnews-sources.opml`.
- `--output-format`: Comma-separated list of output formats to generate (`html`, `csv`, `json`). Use `None` or omit the value for no output. Default is `None`.
- `--output-html-folder`: Output folder for HTML reports. Default is `data/html_reports`.
- `--output-csv-folder`: Output folder for CSV reports. Default is `data/csv_reports`.
- `--output-json-folder`: Output folder for JSON reports. Default is `data/json_reports`.
- `--align-start-to-midnight`: Align the start date to midnight of the first day instead of counting exact hours back. Accepts `True` or `False`. Default is `False`.
- `--align-end-to-midnight`: Align the end date to 23:59:59 of the end day instead of the current time. Accepts `True` or `False`. Default is `False`.
- `--html-img`: Include images in the HTML output. Accepts `True` or `False`. Default is `False`.
- `--max-length-description`: Maximum length for RSS feed descriptions. Default is `200`.
- `--print-retrieved`: Print retrieved articles at the end of processing. Accepts `True` or `False`. Default is `True`.
- `--print-skipped`: Print skipped articles at the end of processing. Accepts `True` or `False`. Default is `False`.
- `--order-by`: Order for HTML output: `date` or `title_date`. Default is `date`.
- `--check-feeds`: Perform a quick RSS health check. Accepts `True` or `False`. Default is `False`.
- `--print-rss-processing-status`: Print status of RSS processing for each entry. Accepts `True` or `False`. Default is `False`.
- `--settings-yaml`: Path to a YAML configuration file. Default is `data/config/settings.yaml`.
- `--single-feed-check FEED_URL`: Perform a quick health check for a single RSS feed URL. Provide the feed URL as an argument.
- `--feed-rules-file`: Path to the YAML file containing global and feed-specific filtering rules. Default is `data/config/feed_rules.yaml`.
- `--use-freshrss-api`: Use the FreshRSS Google Reader API to retrieve articles. Accepts `True` or `False`. Default is `False`. When enabled, FreshRSS credentials must be configured in the OPML file using variables that reference credentials stored in the system keyring (e.g. `${FRESHRSS_API}`, `${FRESHRSS_HOST}` and `${FRESHRSS_USERNAME}`). These variable names must match the corresponding credentials stored in the keyring. By default, credentials are looked up in the `cyberfeedbites` keyring service.
- `--return-raw-json`: Return the raw JSON data generated by CyberFeedBites instead of the standard return value. Accepts `True` or `False`. Default is `False`.

Examples:
- Fetch news from the last 1 day (default):

  ```bash
  python -m cyberfeedbites.src.main
  ```

- Fetch news from 5 to 2 days ago:

  ```bash
  python -m cyberfeedbites.src.main --start 5 --end 2
  ```
- Generate only CSV output:
  ```bash
  python -m cyberfeedbites.src.main --output-format csv
  ```

- CyberFeedBites can quickly check whether RSS feeds in an OPML file are healthy without downloading all articles:

  ```bash
  python -m cyberfeedbites.src.main --opml-filename <opml_file_path> --check-feeds
  ```

  - Prints a summary for each feed with:
    - Total items available.
    - Date and time of the most recent entry.
    - `[STALE!]` alert if the latest entry is older than the configured threshold (`STALE_DAYS_THRESHOLD`, default 30 days).

## Feed Filtering Rules

Article filtering is configured through a dedicated YAML file, `data/config/feed_rules.yaml`.

Rules can be defined globally, applying to all feeds, or individually for specific feeds.

Example:

```yaml
global:
  ignore:
    - name: sponsored_content
      field: title
      operator: contains
      value: sponsored

feeds:
  Example Feed:
    ignore:
      - name: specific_keyword
        field: title
        operator: contains
        value: giveaway
```
Replace Example Feed with the exact feed name as it appears in the OPML file.

- Supported fields:
  - title
  - link
  - description
  - author
  - tags
- Supported operators:
  - contains: Matches if the field contains the specified substring.
  - starts_with: Matches if the field starts with the specified value.
  - has_term: Matches if all specified terms are present as complete words.
Matching is case-insensitive.

Global rules apply to every feed. Feed-specific rules are added to global rules.

If no filtering rules are configured, all articles are retained.

## Output

When requested through `--output-format`, the generated files contain feed entries whose publication dates fall within the configured date range. They are saved in the corresponding output folders (`data/html_reports`, `data/json_reports`, and `data/csv_reports`). By default, no output files are generated. The filenames will be in the following format:

- <prefix>_YYYY-MM-DD_HH-MM-SS.html
- <prefix>_YYYY-MM-DD_HH-MM-SS.json
- <prefix>_YYYY-MM-DD_HH-MM-SS.csv

Where <prefix> is derived from the `category` attribute of the top-level `<outline>` element in the OPML file (with special characters removed and all letters converted to lowercase). If that attribute is missing, the `text` attribute will be used instead. If both are missing, an error will be raised. 

In the provided OPML file, the top-level `<outline>` element contains `category="Cybersecurity News"`, so the resulting filename will begin with `cybersecuritynews`.

Each HTML file contains a table with the following columns:

- **Date**: The date the article was published.
- **Website**: The name of the website and its logo or channel image (from OPML or feed).
- **Title**: The article's title as a clickable link.
- **Description**: A brief description of the article.

Each JSON file has the following format:

- **title**: The title of the article.  
- **link**: The URL to the full article.
- **published**: The date the article was published.
- **source**: The website name of the source.
- **description**: A brief description of the article.  

Each CSV file contains a table with the following columns:

- **Date**: The date the article was published.  
- **Website**: The name of the website.  
- **Title**: The title of the article.  
- **Description**: A brief description of the article.  
- **Link**: The URL to the full article.

## Sample OPML File

The repository includes a sample OPML file (`/data/rss_sources/cybersecnews-sources.opml`) containing a curated list of relevant RSS sources. You can edit this file to add or remove RSS feed URLs according to your preferences or use a custom OPML file by passing its path via the `--opml-filename` option.

## OPML File Structure

CyberFeedBites expects **each OPML file to include only one top-level `<outline>` element** (i.e., one section or feed group, e.g., `<outline text="Cybersecurity News" title="Cybersecurity News Feeds" category="Cybersecurity News">`). Based on this, the program uses the top-level outline's `category` attribute (or `text`, if missing) as the filename prefix when generating reports. If multiple top-level outlines are present in one OPML file, only the first will be processed; others will be ignored. Hence, to organise feeds into multiple categories or sections, split them into separate OPML files—one per category—and run CyberFeedBites separately for each. This keeps the program simple and avoids handling multiple output files or combined reports, while allowing different look-back periods for different categories or sections.

**Important:** CyberFeedBites expects **only one top-level `<outline>` element per OPML file**. The program uses the `category` attribute (or `text` if missing) of this top-level outline for filenames. If multiple top-level outlines exist, only the first is processed; others are ignored.

## Customisation

- You can also add or remove RSS feed sources by editing the `cybersecnews-sources.opml` file. Alternatively, you can use a different OPML file as parameter, allowing multiple feed sets to be maintained separately.
- CyberFeedBites generates HTML output based on a template located in the `data/templates` folder. The template also includes `sorttable.js` to enable sortable tables. You can modify `template.html` and the accompanying `style.css` for customisation. If you choose a different directory to store the HTML reports, ensure the style CSS and `sorttable.js` references are updated accordingly.
- The HTML output can include channel images if `--html-img` is enabled. By default, images are not included.
- The HTML template (`data/templates/template.html`) can be customised along with `style.css` and `sorttable.js`. Ensure references remain correct if the output folder is changed.

## License

This project is licensed under the GPL-3.0 License - see the [LICENSE](LICENSE) file for details.
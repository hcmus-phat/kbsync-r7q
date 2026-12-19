from kbsync.converter import _absolute_url, article_filename, article_to_markdown, slugify

URL = "https://support.optisigns.com/hc/en-us/articles/123-Some-Article"


def md(html: str) -> str:
    return article_to_markdown("Some Article", html, URL, "2026-12-01T10:00:00Z")


def test_header_has_title_url_and_date():
    out = md("<p>Hello</p>")
    assert out.startswith("# Some Article\n\nArticle URL: " + URL + "\nLast updated: 2026-12-01\n")


def test_headings_are_atx_without_bold():
    out = md("<h2><strong>Step 1</strong></h2><h3>Details</h3>")
    assert "## Step 1" in out and "### Details" in out
    assert "**" not in out


def test_code_block_is_fenced_and_verbatim():
    html = '<pre class="wysiwyg-code-block"><code class="language-bash"><span class="token">sudo</span> apt install x_y\n</code></pre>'
    out = md(html)
    assert "```bash\nsudo apt install x_y\n```" in out


def test_language_auto_is_dropped():
    out = md('<pre><code class="language-auto">echo hi</code></pre>')
    assert "```\necho hi\n```" in out


def test_relative_and_anchor_links_become_absolute():
    out = md('<p><a href="/hc/en-us/articles/456">other</a> <a href="#Setup">setup</a></p>')
    assert "[other](https://support.optisigns.com/hc/en-us/articles/456)" in out
    assert f"[setup]({URL}#Setup)" in out


def test_odd_hrefs_are_repaired():
    assert _absolute_url("support@optisigns.com", URL) == "mailto:support@optisigns.com"
    assert _absolute_url("bonus.ly", URL) == "https://bonus.ly"
    assert _absolute_url("//cdn.example.com/a.png", URL) == "https://cdn.example.com/a.png"
    assert _absolute_url("https://x.com/a?b=1&amp;c=2", URL) == "https://x.com/a?b=1&c=2"


def test_scripts_and_widgets_are_removed():
    out = md('<script>alert(1)</script><div role="button">View related links</div><p>Keep me</p><button>Click</button>')
    assert "alert" not in out and "View related links" not in out and "Click" not in out
    assert "Keep me" in out


def test_youtube_iframe_becomes_link():
    out = md('<iframe src="//www.youtube-nocookie.com/embed/abc"></iframe>')
    assert "[YouTube video](https://www.youtube-nocookie.com/embed/abc)" in out


def test_images_keep_alt_and_absolute_src():
    out = md('<img src="/hc/article_attachments/9" alt="Add  Screen dialog" width="300">')
    assert "![Add Screen dialog](https://support.optisigns.com/hc/article_attachments/9)" in out


def test_single_cell_table_becomes_callout():
    html = "<figure><table><tr><td><strong>NOTE</strong></td></tr><tr><td>Be careful.</td></tr></table></figure>"
    out = md(html)
    assert "> **NOTE**" in out and "> Be careful." in out
    assert "|" not in out


def test_data_table_stays_a_table():
    html = "<table><tr><th>Type</th><th>Value</th></tr><tr><td>CNAME</td><td>login</td></tr></table>"
    out = md(html)
    assert "| Type | Value |" in out and "| CNAME | login |" in out


def test_layout_table_is_flattened():
    html = "<table><tr><td><ul><li>one</li></ul></td><td><img src='/a.png' alt='pic'></td></tr></table>"
    out = md(html)
    assert "- one" in out and "![pic](" in out and "| --- |" not in out


def test_whitespace_is_tidied():
    out = md("<p>a&nbsp;b</p><p></p><p></p><hr><hr><p>c</p>")
    assert "a b" in out and "\n\n\n" not in out
    assert out.count("---") == 1


def test_slugify_and_filename():
    assert slugify("Wi-Fi: Set up!") == "wi-fi-set-up"
    assert slugify("Café über") == "cafe-uber"
    assert slugify("!!!") == "article"
    assert article_filename(42, "Hello World") == "42-hello-world.md"

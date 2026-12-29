from backend.agents.handbook_rag.chunker import (
    MAX_CHARS,
    MAX_WORDS,
    WINDOW_OVERLAP,
    WINDOW_WORDS,
    chunk_markdown,
    lost_shortcodes,
    page_url,
    window_chunks,
)

FM = "---\ntitle: Support\n---\n"


def chunks(body):
    return chunk_markdown("handbook/support/_index.md", FM + body)


def test_sections_do_not_mix_and_keep_heading_path():
    a, b = chunks("## Alpha\n\none\n\n### Beta\n\ntwo\n")
    assert (a.heading_path, a.anchor, a.body.strip()) == ("Alpha", "alpha", "one")
    assert (b.heading_path, b.anchor, b.body.strip()) == ("Alpha > Beta", "beta", "two")
    assert b.indexed_text.startswith("Support\nAlpha > Beta\n")


def test_anchors_match_the_published_site():
    # comprobados en handbook.gitlab.com el 2026-12-07
    c = chunks(
        "## What does the Support Team do?\n\nx\n\n"
        "## How our team helps fellow team members at all levels -- Helping Hierarchy\n\nx\n"
    )
    assert [x.anchor for x in c] == [
        "what-does-the-support-team-do",
        "how-our-team-helps-fellow-team-members-at-all-levels--helping-hierarchy",
    ]


def test_explicit_and_repeated_anchors():
    c = chunks("## Edit it {#my-id}\n\nx\n\n## Scope\n\nx\n\n## Scope\n\nx\n")
    assert [x.anchor for x in c] == ["my-id", "scope", "scope-1"]
    assert c[0].heading_path == "Edit it"


def test_hash_inside_code_is_not_a_heading():
    c = chunks("## Run\n\n```bash\n# not a heading\nls\n```\n")
    assert len(c) == 1 and "# not a heading" in c[0].body


def test_level_five_stays_in_its_section():
    c = chunks("#### Four\n\na\n\n##### Five\n\nb\n")
    assert len(c) == 1 and "Five" in c[0].body


def test_text_before_first_heading_and_empty_sections():
    c = chunks("intro\n\n## Empty\n\n## Full\n\nx\n")
    assert [(x.heading_path, x.anchor) for x in c] == [("", ""), ("Full", "full")]


def test_long_section_is_split_without_losing_words():
    body = "\n\n".join(" ".join(f"w{i}_{j}" for j in range(100)) for i in range(10))
    c = chunks("## Long\n\n" + body)
    assert len(c) > 1 and {x.anchor for x in c} == {"long"}
    assert all(len(x.body.split()) <= MAX_WORDS for x in c)
    assert " ".join(x.body for x in c).split() == body.split()
    assert [x.ord for x in c] == list(range(len(c)))


def test_long_table_repeats_header():
    rows = "\n".join(f"| name{i} | " + "word " * 20 + "|" for i in range(60))
    c = chunks("## T\n\n| Name | Text |\n|---|---|\n" + rows)
    assert len(c) > 1
    assert all(x.body.lstrip().startswith("| Name | Text |\n|---|---|") for x in c)


def test_giant_unbroken_line_is_cut():
    c = chunks("## G\n\n" + "a" * 50_000)
    assert all(len(x.body) <= MAX_CHARS for x in c)
    assert sum(x.body.count("a") for x in c) == 50_000


def test_shortcodes_keep_inner_text():
    text = '## S\n\n{{% alert title="Note" %}}\nkeep me\n{{% /alert %}}\n\n{{< member-by-name "X" >}}\n'
    assert "keep me" in chunks(text)[0].body and "{{" not in chunks(text)[0].body
    assert lost_shortcodes(text) == {"member-by-name": 1}


def test_html_comments_and_drafts_are_dropped():
    assert "hidden" not in chunks("## A\n\nx <!-- hidden -->\n")[0].body
    assert chunk_markdown("handbook/a.md", "---\ntitle: A\ndraft: true\n---\n## A\n\nx\n") == []


def test_page_url():
    assert (
        page_url("handbook/support/_index.md", "a")
        == "https://handbook.gitlab.com/handbook/support/#a"
    )
    assert (
        page_url("handbook/finance/billing-ops-GPO/x.md")
        == "https://handbook.gitlab.com/handbook/finance/billing-ops-gpo/x/"
    )


def test_html_comment_marker_in_code_does_not_swallow_text():
    c = chunks("## A\n\nUse `<!--` to open.\n\nkeep me\n\nand `-->` to close.\n")
    assert "keep me" in c[0].body


def test_unreadable_front_matter_uses_file_name():
    c = chunk_markdown("handbook/support/on-call.md", "---\ntitle: a: b: [\n---\n## A\n\nx\n")
    assert c[0].title == "on-call"


def test_long_list_keeps_its_lines():
    c = chunks("## L\n\n" + "\n".join(f"- item {i} " + "word " * 10 for i in range(60)))
    assert len(c) > 1 and all(x.body.startswith("- item") for x in c)


def words(n, start=0):
    return " ".join(f"w{i}" for i in range(start, start + n))


def test_windows_overlap_50_words():
    assert (WINDOW_WORDS, WINDOW_OVERLAP) == (500, 50)
    windows = window_chunks("handbook/support/a.md", FM + "## A\n\n" + words(1000) + "\n")
    assert [w.body.split()[0] for w in windows] == ["w0", "w450", "w900"]
    assert [len(w.body.split()) for w in windows] == [500, 500, 100]
    assert [w.ord for w in windows] == [0, 1, 2]


def test_window_takes_section_where_it_starts():
    text = FM + "## A\n\n" + words(300) + "\n\n## B\n\n" + words(700, 300) + "\n"
    windows = window_chunks("handbook/support/a.md", text)
    assert [(w.anchor, w.heading_path) for w in windows] == [("a", "A"), ("b", "B"), ("b", "B")]
    assert windows[0].body.split()[-1] == "w499"  # entra en B sin cortar
    assert windows[0].title == "Support"


def test_windows_never_cross_files_and_skip_drafts():
    a = window_chunks("handbook/a.md", "## A\n\n" + words(100) + "\n")
    b = window_chunks("handbook/b.md", "## B\n\n" + words(100, 100) + "\n")
    assert [(w.path, w.body) for w in a + b] == [
        ("handbook/a.md", words(100)),
        ("handbook/b.md", words(100, 100)),
    ]
    assert window_chunks("handbook/c.md", "---\ntitle: C\ndraft: true\n---\n## C\n\nx\n") == []


def test_windows_strip_shortcodes_like_sections():
    text = FM + (
        "intro\n\n## S\n\n{{% alert %}}\nkeep me\n{{% /alert %}} x <!-- hidden -->\n\n"
        "```\n# code\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    )
    windows = window_chunks("handbook/support/a.md", text)
    sections = chunks(text[len(FM) :])
    assert len(windows) == 1
    assert windows[0].body.split() == " ".join(c.body for c in sections).split()


def test_window_over_max_chars_is_split_by_chars():
    cjk = "字" * (MAX_CHARS * 2 + 10)
    windows = window_chunks("handbook/a.md", "## A\n\n" + cjk + "\n")
    assert [len(w.body) for w in windows] == [MAX_CHARS, MAX_CHARS, 10]
    assert "".join(w.body for w in windows) == cjk

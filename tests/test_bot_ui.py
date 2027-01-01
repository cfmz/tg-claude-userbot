from app import bot_ui


def test_esc_and_link():
    assert bot_ui.esc("<b>&") == "&lt;b&gt;&amp;"
    link = bot_ui.link("https://t.me/x?a=1&b=2")
    assert link.count("&amp;") == 2  # escaped in href and in visible text
    assert "?" in link and 'href="https://t.me/x?a=1&amp;b=2"' in link
    assert bot_ui.code("<x>") == "<code>&lt;x&gt;</code>"


def test_duration():
    assert bot_ui.duration(45) == "45 с"
    assert bot_ui.duration(600) == "10 мин"
    assert bot_ui.duration(3660) == "1 ч 1 мин"


def test_task_line_is_html_safe():
    task = {
        "id": 3, "action": "comment_loop", "status": "active", "runs_done": 1, "max_runs": 5,
        "next_run_at": 0, "target_json": '{"chat": "@c", "link": "https://t.me/c/1"}',
    }
    line = bot_ui.task_line(task, "Europe/Samara")
    assert "Задача #3" in line and "<b>" in line
    assert "https://t.me/c/1" in line
    assert "1 из 5" in line


def test_run_report_escapes_text():
    task = {"id": 7, "max_runs": 3}
    report = bot_ui.run_report(task, True, "<script>", None, 1, 0, "Europe/Samara", False)
    assert "&lt;script&gt;" in report and "<script>" not in report
    assert "Запусков: 1 из 3" in report

    report = bot_ui.run_report(task, False, "x", "bad <err>", 1, 0, "Europe/Samara", True)
    assert "&lt;err&gt;" in report and "Холостой режим" in report


def test_run_report_unlimited():
    task = {"id": 9, "max_runs": 0}
    report = bot_ui.run_report(task, True, "текст", None, 42, 0, "Europe/Samara", False)
    assert "без ограничений" in report


def test_split_text_chunks_long_answers():
    assert bot_ui.split_text("") == []
    assert bot_ui.split_text("короткий ответ") == ["короткий ответ"]
    long = "\n".join(["строка"] * 500)
    chunks = bot_ui.split_text(long, limit=100)
    assert len(chunks) > 1 and all(len(c) <= 100 for c in chunks)
    assert "\n".join(chunks) == long
    assert all(len(c) <= 50 for c in bot_ui.split_text("x" * 160, limit=50))

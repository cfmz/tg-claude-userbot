from types import SimpleNamespace as NS

from app.tglink import PostRef, from_forward, parse_ref


def test_links():
    assert parse_ref("под https://t.me/some_chan/12 через 5 минут") == PostRef("@some_chan", 12)
    assert parse_ref("t.me/c/123456/7") == PostRef(123456, 7)
    assert parse_ref("t.me/c/123456/5/7") == PostRef(123456, 7)
    assert parse_ref("@channel 1234") == PostRef("@channel", 1234)
    assert parse_ref("напиши @channel 3 слова").post_id is None
    assert parse_ref("нет ссылки") is None


def test_forward():
    fwd = NS(channel_post=9, from_id=NS(channel_id=55))
    assert from_forward(fwd, NS(username="news")) == PostRef("@news", 9)
    assert from_forward(fwd) == PostRef(55, 9)
    assert from_forward(NS(channel_post=None, from_id=None)) is None

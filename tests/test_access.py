import asyncio

from app.access import Access
from app.storage import Storage


def test_owner_only():
    async def go():
        st = await Storage(":memory:").open()
        fixed = Access(st, 1)
        assert await fixed.allowed(1) and not await fixed.allowed(2)
        first = Access(st, None)
        assert await first.allowed(5) and not await first.allowed(6)
        assert not await Access(st, None).allowed(6)
        await st.close()

    asyncio.run(go())

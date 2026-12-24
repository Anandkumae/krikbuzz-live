import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_demo_match_is_available_and_ball_replay_is_ordered() -> None:
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            matches_response = await client.get("/api/matches")
            balls_response = await client.get("/api/matches/demo/balls?since=0")

            assert matches_response.status_code == 200
            demo_matches = [
                match for match in matches_response.json() if match["id"] == "demo"
            ]
            assert len(demo_matches) == 1
            assert demo_matches[0]["score"] is not None
            assert (
                demo_matches[0]["score"]["innings_number"]
                == demo_matches[0]["current_innings"]
            )
            assert (
                demo_matches[0]["score"]["cycle_number"]
                == demo_matches[0]["current_cycle"]
            )
            assert balls_response.status_code == 200
            balls = balls_response.json()["balls"]
            sequences = [ball["seq"] for ball in balls]
            assert sequences == sorted(sequences)
            assert all(seq > 0 for seq in sequences)
            if sequences:
                replay = await client.get(
                    "/api/matches/demo/balls",
                    params={
                        "since": sequences[-2] if len(sequences) > 1 else 0
                    },
                )
                assert [
                    ball["seq"] for ball in replay.json()["balls"]
                ] == sequences[-1:]

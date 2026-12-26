from app.models import Ball, Match


def test_match_ball_replay_is_ordered_and_excludes_since_sequence(
    api_client, test_engine
):
    with test_engine.begin() as connection:
        connection.execute(
            Match.__table__.insert(),
            {
                "id": "demo",
                "title": "Demo T20",
                "home_team": "Harbor Hawks",
                "away_team": "Metro Meteors",
                "status": "live",
                "current_loop": 0,
            },
        )
        connection.execute(
            Ball.__table__.insert(),
            [
                {
                    "match_id": "demo",
                    "seq": seq,
                    "loop_no": 0,
                    "innings": 1,
                    "over": 1,
                    "legal_ball_number": seq,
                    "batter": "A",
                    "bowler": "B",
                    "bat_runs": seq - 1,
                    "extra_runs": 0,
                    "extra_type": "none",
                    "runs_completed": 0,
                    "wicket": False,
                }
                for seq in (1, 2, 3)
            ],
        )

    response = api_client.get("/api/matches/demo/balls?since=1")

    assert response.status_code == 200
    assert [ball["seq"] for ball in response.json()["balls"]] == [2, 3]
    assert all(ball["type"] == "ball" for ball in response.json()["balls"])
    assert response.json()["balls"][1]["total_runs"] == 2
    assert all(isinstance(ball["created_at"], str) for ball in response.json()["balls"])


def test_list_matches_and_missing_match_ball_replay(api_client, test_engine):
    with test_engine.begin() as connection:
        connection.execute(
            Match.__table__.insert(),
            {
                "id": "demo",
                "title": "Demo T20",
                "home_team": "Harbor Hawks",
                "away_team": "Metro Meteors",
                "status": "live",
                "current_loop": 0,
            },
        )

    matches = api_client.get("/api/matches")
    missing = api_client.get("/api/matches/missing/balls")

    assert matches.status_code == 200
    assert matches.json()[0]["id"] == "demo"
    assert missing.status_code == 404

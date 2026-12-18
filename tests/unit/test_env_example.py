from pathlib import Path


def test_env_example_documents_jwt_secret():
    env_example = Path(__file__).resolve().parents[2] / "env.example.txt"
    lines = env_example.read_text(encoding="utf-8").splitlines()

    assert "# JWT signing secret used by the API" in lines
    assert "JWT_SECRET_KEY=change-me" in lines

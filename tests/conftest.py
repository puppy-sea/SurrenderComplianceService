import pytest
from pydantic_settings import BaseSettings


class TestSettings(BaseSettings):
    __test__ = False
    providers: str = "[]"
    routing: str = "{}"
    sensitive_tasks: str = "[]"
    model_config = {"env_file": ".env.test", "env_file_encoding": "utf-8"}


@pytest.fixture
def test_settings():
    return TestSettings()
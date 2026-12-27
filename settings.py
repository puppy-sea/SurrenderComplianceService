"""全局配置 — 从 .env 读取，有默认值"""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """应用配置"""

    # ---------- LLM ----------
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""

    # ---------- MySQL ----------
    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_database: str = "surrender_compliance"

    # ---------- Redis ----------
    redis_url: str = "redis://localhost:6379/0"

    # ---------- Elasticsearch ----------
    es_host: str = "http://localhost:9200"
    es_index_compliance_scripts: str = "compliance_scripts"

    # ---------- Milvus ----------
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_collection_scripts: str = "compliance_scripts"

    # ---------- 模型配置 ----------
    fast_model: str = "gpt-4o-mini"       # 意图识别、槽位抽取
    large_model: str = "gpt-4o"           # 话术生成
    judge_model: str = "claude-haiku-5-5" # 合规语义裁判（不与生成同源）

    # ---------- 系统参数 ----------
    turn_deadline_seconds: float = 3.5
    rag_score_threshold: float = 0.45
    intent_confidence_threshold: float = 0.7
    max_retry_attempts: int = 3
    max_repair_attempts: int = 2

    # ---------- LLM Gateway 配置 ----------
    providers: str = "[]"       # provider 定义列表 JSON
    routing: str = "{}"         # task_type → routes 映射 JSON
    sensitive_tasks: str = "[]" # 含敏感数据的 task_type 列表

    @property
    def mysql_url(self) -> str:
        return (
            f"mysql+pymysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
            f"?charset=utf8mb4"
        )

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


# 全局单例
settings = Settings()
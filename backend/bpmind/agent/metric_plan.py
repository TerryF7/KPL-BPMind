"""宽泛的表现对比只让模型填写统计指标，查询主体与执行边界由程序锁定。"""

from langchain_core.messages import SystemMessage
from pydantic import Field

from ..schemas import Metric, StrictModel
from ..services.telemetry import model_request
from .replies import validate_response


class MetricPlan(StrictModel):
    metrics: list[Metric] = Field(min_length=1, max_length=3)


async def plan_metrics(model, question):
    schema = {"name": "MetricPlan", "strict": True, "schema": MetricPlan.model_json_schema()}
    planner = model.bind(response_format={"type": "json_schema", "json_schema": schema})
    messages = [SystemMessage("根据用户想比较的维度选一至三个统计指标。不要解答、调用工具或改动查询对象。"
                              "关注热度选 BP 率，关注优先级选一抢，关注战绩选胜率。"), ("user", question)]
    raw = validate_response(await model_request(lambda: planner.ainvoke(messages), step="metric_plan"))
    return tuple(dict.fromkeys(MetricPlan.model_validate_json(raw.text).metrics))

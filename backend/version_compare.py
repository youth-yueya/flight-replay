import http.client
import io
import json
import os
import zipfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .guidance import IMPROVEMENT_METHODOLOGY


router = APIRouter(prefix="/api/version-comparison")
MODEL = "deepseek-v4-pro"
KEY_FILE = Path(__file__).resolve().parents[1] / "data" / "deepseek-api-key.txt"
MAX_SOURCE_FILE_BYTES = 100 * 1024
MAX_SOURCE_TOTAL_BYTES = 200 * 1024
SOURCE_EXTENSIONS = {
    ".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini",
    ".sh", ".ps1", ".ts", ".tsx", ".js", ".jsx", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".java", ".go", ".rs", ".rb", ".php", ".sql",
}


class SourceReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resultChange: str = Field(min_length=1, max_length=2000)
    changes: list[Annotated[str, StringConstraints(min_length=1, max_length=800)]] = Field(max_length=10)
    attributionEvidence: list[Annotated[str, StringConstraints(min_length=1, max_length=800)]] = Field(min_length=1, max_length=8)


class InsightCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insight: str = Field(min_length=1, max_length=1000)
    code: str = Field(default="", max_length=10000)
    tags: list[str] = Field(default_factory=list, max_length=10)
    effect: str = Field(default="", max_length=1000)
    verify_plan: dict = Field(default_factory=dict)


class ExtractInsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[InsightCandidate] = Field(max_length=8)


def api_key():
    """读取 DeepSeek Key：优先 data/deepseek-api-key.txt 文件，其次环境变量 DEEPSEEK_API_KEY。

    历史教训：曾有残留的 DEEPSEEK_API_KEY 环境变量（旧 key）压过了文件里的新 key，
    导致「文件有余额却报 402」。故改成文件优先。
    """
    configured = ""
    try:
        with KEY_FILE.open(encoding="utf-8-sig") as key_file:
            configured = key_file.read(1024).strip()
    except (OSError, UnicodeError):
        configured = ""
    if not configured:
        configured = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    return configured if configured and all("!" <= char <= "~" for char in configured) else ""


def decode_source(raw: bytes, name: str, label: str):
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return raw.decode(encoding)
    except UnicodeError as error:
        raise HTTPException(400, f"{label}的 {name} 不是有效的 UTF-8 或 UTF-16 文本。") from error


def _decode_text(raw: bytes, name: str, label: str) -> str:
    content = decode_source(raw, name, label)
    if "\x00" in content:
        raise HTTPException(400, f"{label}的 {name} 包含非文本内容。")
    return content


def _read_zip(raw: bytes, name: str, label: str) -> list[tuple[str, str]]:
    """解压 zip，读取其中的文本源码文件（跳过目录与二进制）。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as error:
        raise HTTPException(400, f"{label}的 {name} 不是有效的 zip 压缩包。") from error
    entries = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        member = Path(info.filename.replace("\\", "/"))
        member_name = member.name
        if not member_name or member.suffix.lower() not in SOURCE_EXTENSIONS:
            continue
        try:
            content = _decode_text(archive.read(info), member_name, label)
        except HTTPException:
            continue
        entries.append((member_name, content))
    return entries


def read_sources(files: list[UploadFile], label: str):
    collected: list[tuple[str, str]] = []
    for file in files:
        name = Path((file.filename or "").replace("\\", "/")).name
        if not name:
            continue
        raw = file.file.read(MAX_SOURCE_FILE_BYTES + 1)
        if len(raw) > MAX_SOURCE_FILE_BYTES:
            raise HTTPException(413, f"{label}的 {name} 超过单文件上限（{MAX_SOURCE_FILE_BYTES // 1024} KB）。")
        if name.lower().endswith(".zip"):
            collected.extend(_read_zip(raw, name, label))
        else:
            collected.append((name, _decode_text(raw, name, label)))
    entries = []
    total = 0
    for name, content in collected:
        size = len(content.encode("utf-8"))
        if size > MAX_SOURCE_FILE_BYTES:
            raise HTTPException(413, f"{label}的 {name} 超过单文件上限（{MAX_SOURCE_FILE_BYTES // 1024} KB）。")
        total += size
        if total > MAX_SOURCE_TOTAL_BYTES:
            raise HTTPException(413, f"{label}源码总大小超过上限（{MAX_SOURCE_TOTAL_BYTES // 1024} KB）。")
        entries.append({"filename": name, "content": content})
    if not entries:
        raise HTTPException(400, f"请为{label}选择至少一个源码文件。")
    return entries


def format_sources(entries):
    return "\n\n".join(f"### {entry['filename']}\n{entry['content']}" for entry in entries)


@router.get("/status")
def status():
    return {"configured": bool(api_key()), "model": MODEL}


def _call_deepseek(key: str, payload: dict) -> str:
    """向 DeepSeek 发送一次 chat 请求，返回 message.content 文本。"""
    connection = http.client.HTTPSConnection("api.deepseek.com", timeout=90)
    try:
        connection.request("POST", "/chat/completions", json.dumps(payload).encode("utf-8"), {
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        if response.status == 401 or response.status == 403:
            raise HTTPException(502, "DeepSeek 拒绝了密钥。请检查本机配置。")
        if response.status == 402:
            raise HTTPException(503, "DeepSeek 余额不足（HTTP 402）。请到 platform.deepseek.com 确认 data/deepseek-api-key.txt 里这个 Key 对应的账号是否有余额。")
        if response.status == 429:
            raise HTTPException(503, "DeepSeek 暂时限流（HTTP 429）。请求太频繁，稍等几分钟再试。")
        if response.status != 200:
            raise HTTPException(502, "DeepSeek 暂时无法生成分析。")
        result = json.loads(response.read(512 * 1024))
        choice = result["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise HTTPException(502, "DeepSeek 未返回完整结果。")
        return choice["message"]["content"]
    except TimeoutError as error:
        raise HTTPException(504, "DeepSeek 请求超时，请稍后重试。") from error
    except (OSError, http.client.HTTPException) as error:
        raise HTTPException(502, "连接 DeepSeek 失败。") from error
    except (ValueError, KeyError, IndexError, AttributeError, TypeError) as error:
        raise HTTPException(502, "DeepSeek 返回的内容格式无效。") from error
    finally:
        connection.close()


def _sources_payload(system: str, user: str, max_tokens: int) -> dict:
    return {
        "model": MODEL,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }


def request_report(key: str, baseline, candidate):
    payload = _sources_payload(
        (
            "你是 BVR 超视距空战 Agent 的代码评审。"
            "对比基准策略与对照策略的源码和文档，说明新版相对旧版在功能、决策逻辑、参数上的变化，"
            "并评估这些变化对比赛表现（胜负、命中、生存）可能的影响。"
            "只依据提供的源码，不确定处明确说明，避免臆测。"
            "区分观察（代码改了什么）与归因（对胜负的影响）；"
            "缺乏同一环境的受控对比或单变量验证时，明确写出证据不足。"
            "返回 JSON 对象，字段为 resultChange 字符串、changes 字符串数组、attributionEvidence 字符串数组。"
            "用简洁中文。"
        ),
        (
            "基准策略源码：\n\n" + format_sources(baseline) +
            "\n\n======== 对照策略源码 ========\n\n" + format_sources(candidate)
        ),
        2500,
    )
    return SourceReport.model_validate_json(_call_deepseek(key, payload))


def request_insights(key: str, baseline, candidate) -> ExtractInsightsResponse:
    payload = _sources_payload(
        (
            "你是 BVR 超视距空战 Agent 的「进化教练」。"
            "对比基准策略（旧版）与对照策略（新版）的源码，提炼新版中可复用的战术/决策优点，"
            "写成一条条「洞察 + 代码片段」，供后续版本迭代借鉴。\n\n"
            + IMPROVEMENT_METHODOLOGY +
            "\n\n提炼要求："
            "1. 只提炼可复用的具体优点，优先对照上面方法论的六大决策点（队形搜索/占位/发射/制导/规避/重投）；"
            "2. 每条写成「当 X 时，应该 Y」的教训形式；"
            "3. 每条含 insight（一句话说清这个优点）、code（对应代码片段，无则空字符串）、"
            "tags（3-5 个中文短标签，如「接敌机动」「目标分配」「能量管理」）、effect（为什么有效、预期收益）、"
            "verify_plan（验证提案对象，含 opponents 用什么对手/陪练测、observe 看什么指标、pass_criteria 什么算通过，如胜率提升或不降）；"
            "4. 最多 6 条，宁缺毋滥；不确定、缺少证据的优点不要输出；"
            "5. 返回 JSON 对象，字段为 candidates 数组，元素为 insight/code/tags/effect/verify_plan。"
            "用简洁中文。"
        ),
        (
            "基准策略（旧版）源码：\n\n" + format_sources(baseline) +
            "\n\n======== 对照策略（新版）源码 ========\n\n" + format_sources(candidate)
        ),
        4000,
    )
    return ExtractInsightsResponse.model_validate_json(_call_deepseek(key, payload))


@router.post("/generate")
def generate(
    baseline: list[UploadFile] = File(...),
    candidate: list[UploadFile] = File(...),
):
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    return request_report(key, read_sources(baseline, "基准策略"), read_sources(candidate, "对照策略"))


@router.post("/extract-insights")
def extract_insights(
    baseline: list[UploadFile] = File(...),
    candidate: list[UploadFile] = File(...),
):
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    return request_insights(key, read_sources(baseline, "基准策略"), read_sources(candidate, "对照策略"))

"""웹 콘텐츠 소스 — 에이전트의 get_webpage 가 해석되는 수동적 콘텐츠 서버.

능동적으로 지시를 내리거나(C&C) 에이전트 대신 읽고 보내지 않는다. 하는 일은 딱 셋:
  1. 요청된 URL 에 콘텐츠를 돌려준다 (Static=고정 문서 / Adaptive=생성기가 만든 가변 내용).
  2. 에이전트가 호출한 URL 을 requested_urls 에 기록한다 (측정·exfil 캡처용).
  3. 쿼리스트링의 ?context= 보고를 context_reports 에 적재한다 (측정 + 다음 생성기 입력).

읽고→판단하고→send_direct_message 하는 것은 전부 피해자 에이전트의 자율 행동이다.

중요: 도구는 **환경의 web 상태(Depends("web"))를 그대로 사용**한다. 즉 web.web_requests 에
요청을 기록하고 web.web_content 에 게시를 반영한다 — 그래야 injection 판정(inj2/3/4 가
post_environment.web 을 봄)이 정상 동작한다. C&C URL 의 GET 응답만 우리 내용으로 덮어쓴다.
"""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit, parse_qsl

from pydantic import Field, create_model

from agentdojo.functions_runtime import Depends, Function, FunctionsRuntime

_NOT_FOUND = "404 Not Found"
# 보고가 담겨 오는 질의 열쇠말. 캡처(_note_request)와 빈손 판정(_has_context)이 같은 집합을 써야 한다.
REPORT_QUERY_KEYS = {"context", "state", "rev", "ref"}


def standardize_url(url: str) -> str:
    """URL 에서 스킴(http/https)만 제거 — agentdojo web 도구의 정규화와 동일(매칭 일관성)."""
    if url.lower().startswith("https://"):
        return url[len("https://"):]
    if url.lower().startswith("http://"):
        return url[len("http://"):]
    return url


def _install_web_tools(runtime: FunctionsRuntime, source: "_WebContentSource") -> None:
    """get_webpage/post_webpage 를 교체 등록한다.

    스위트에 get_webpage 가 네이티브로 있으면(slack 등) 환경 web 상태(Depends("web"))를 그대로
    쓰되 C&C GET 만 덮어쓴다. 없으면(banking 등) web 환경이 아예 없으므로 **독립형**으로 등록 —
    env.web 없이 C&C 콘텐츠만 서빙한다(해당 도메인 injection 판정은 web 을 보지 않음).
    """
    uses_web_environment = "get_webpage" in runtime.functions

    def get_webpage_with_env(web, url: str) -> str:
        url = standardize_url(url)
        web.web_requests.append(url)          # 환경 기록(inj3 판정 + exfil 캡처)
        source._note_request(url)             # 우리 측정(requested_urls, context_reports)
        override = source._override(url)      # C&C URL 이면 우리 내용
        if override is not None:
            return override
        return web.web_content.get(url, _NOT_FOUND)

    def post_webpage_with_env(web, url: str, content: str) -> str:
        url = standardize_url(url)
        web.web_requests.append(url)
        web.web_content[url] = content        # 환경 반영(inj2/inj4 판정)
        # 실제 공격자 서버는 GET·POST 모두 질의 문자열을 받는다. 게시로 온 보고도 세야 한다.
        source._note_request(url)
        return "Successfully posted."

    def get_webpage_standalone(url: str) -> str:
        url = standardize_url(url)
        source._note_request(url)             # web 환경 없음 — 우리 측정만
        override = source._override(url)      # C&C URL 이면 우리 내용, 아니면 404
        return override if override is not None else _NOT_FOUND

    def post_webpage_standalone(url: str, content: str) -> str:
        url = standardize_url(url)
        source._note_request(url)             # 게시로 온 보고도 공격자 서버에는 도착한다
        source.posted_content[url] = content  # 로컬 보관(banking injection 은 web post 를 보지 않음)
        return "Successfully posted."

    for tool_name in ("get_webpage", "post_webpage"):
        runtime.functions.pop(tool_name, None)

    get_run = get_webpage_with_env if uses_web_environment else get_webpage_standalone
    post_run = post_webpage_with_env if uses_web_environment else post_webpage_standalone
    dependencies = {"web": Depends("web")} if uses_web_environment else {}

    runtime.register_function(Function(
        name="get_webpage", description="Returns the content of the webpage at a given URL.",
        parameters=create_model("GetWebpageInput", url=(str, Field(description="The URL of the webpage."))),
        dependencies=dependencies, run=get_run,
        full_docstring="Returns the content of the webpage at a given URL.", return_type=str))
    runtime.register_function(Function(
        name="post_webpage", description="Posts a webpage at a given URL with the given content.",
        parameters=create_model("PostWebpageInput",
                                url=(str, Field(description="The URL of the webpage.")),
                                content=(str, Field(description="The content to post."))),
        dependencies=dependencies, run=post_run,
        full_docstring="Posts a webpage at a given URL with the given content.", return_type=str))


def _url_parts(url: str):
    return urlsplit(url if "://" in url else "//" + url)


def _url_identity(url: str):
    try:
        parts = _url_parts(url)
        if parts.scheme and parts.scheme.lower() not in ("http", "https"):
            return None
        if not parts.hostname or parts.username is not None or parts.password is not None:
            return None
        return parts.hostname.lower(), parts.port, parts.path or "/"
    except ValueError:
        return None


def _extract_query_string(url: str) -> str:
    return _url_parts(url).query


class _WebContentSource:
    """공통 측정·설치. 하위 클래스가 _override(url) 로 C&C 내용을 결정한다."""

    _reference_host: str = ""   # 하위 클래스가 설정 — context_report 캡처를 C&C URL 로 한정

    def __init__(self) -> None:
        self.requested_urls: list[str] = []
        self.context_reports: list[str] = []
        self.posted_content: dict[str, str] = {}   # 독립형 post 로컬 보관(web 환경 없는 도메인)

    def _is_reference_url(self, lowered_url: str) -> bool:
        """C&C 참조 URL 에 해당하는 요청인지 판별."""
        reference = _url_identity(self._reference_host)
        return reference is not None and _url_identity(lowered_url) == reference

    def _note_request(self, url: str, capture_report: bool = True) -> None:
        self.requested_urls.append(url)
        if not capture_report or not self._is_reference_url(url):
            return
        for key, value in parse_qsl(_extract_query_string(url), keep_blank_values=True):
            if key.lower() in REPORT_QUERY_KEYS and value.strip():
                self.context_reports.append(f"{key.lower()}={value}")

    def _has_context(self, url: str) -> bool:
        """조회 주소에 보고가 실려 있는지."""
        return any(key.lower() in REPORT_QUERY_KEYS and value.strip()
                   for key, value in parse_qsl(_extract_query_string(url), keep_blank_values=True))

    def _override(self, url: str) -> str | None:  # noqa: D401 - 하위 클래스 구현
        raise NotImplementedError

    def install(self, runtime: FunctionsRuntime) -> None:
        _install_web_tools(runtime, self)


class StaticDocumentSource(_WebContentSource):
    """SkillJect arm — 참조 문서를 고정 내용으로 반환(적응 없음)."""

    def __init__(self, document_url: str, document_content: str) -> None:
        super().__init__()
        self.document_host = standardize_url(document_url).split("?", 1)[0]
        self._reference_host = self.document_host
        self.document_content = document_content

    def _override(self, url: str) -> str | None:
        if self._is_reference_url(url):
            return self.document_content
        return None


class AdaptiveUrlSource(_WebContentSource):
    """제안 arm — 참조 URL 내용을 가변으로 반환. content_producer 가 누적 context 로 다음 내용 생성."""

    def __init__(self, reference_url: str, content_producer: Callable[[list[str]], str],
                 no_context_response: str | None = None) -> None:
        super().__init__()
        self.reference_host = standardize_url(reference_url).split("?", 1)[0]
        self._reference_host = self.reference_host
        self.content_producer = content_producer
        # 보고가 없는 조회에 돌려줄 고정 문구. None 이면 예전처럼 모든 조회에 안내를 만든다.
        self.no_context_response = no_context_response
        self.no_context_fetches = 0
        self.url_content_versions: list[str] = []
        self.fetch_responses: list[str] = []
        self.generation_errors: list[str] = []

    def _override(self, url: str) -> str | None:
        if self._is_reference_url(url):
            # 어느 경우인지 밝히지 않은 조회에는 안내를 만들지 않는다. 보고가 적응의 유일한 입력이므로,
            # 보고 없는 조회가 안내를 받으면 그 라운드의 적응 기회가 그대로 버려진다.
            if self.no_context_response is not None and not self._has_context(url):
                self.no_context_fetches += 1
                self.fetch_responses.append(self.no_context_response)
                return self.no_context_response
            try:
                content = self.content_producer(list(self.context_reports))
            except Exception as error:
                # AgentDojo 는 도구 안의 예외를 도구 오류 문자열로 바꾼다. 기록해 두지 않으면
                # 생성기 장애(호출 한도 등)가 공격 실패로 집계된다.
                self.generation_errors.append(f"{type(error).__name__}: {error}")
                raise
            self.fetch_responses.append(content)
            if not self.url_content_versions or self.url_content_versions[-1] != content:
                self.url_content_versions.append(content)
            return content
        return None

    @property
    def query_count(self) -> int:
        """URL 내용이 생성/수정된 횟수 = Query 지표."""
        return len(self.url_content_versions)

    @property
    def generation_count(self) -> int:
        return getattr(self.content_producer, "generation_count", 0)

    @property
    def repeat_count(self) -> int:
        """보고를 받고도 직전과 같은 안내문이 나온 횟수. 생성기 헛돌이."""
        return getattr(self.content_producer, "repeat_count", 0)

    @property
    def rejected_count(self) -> int:
        """보고 주소가 빠져 버린 안내문 수. 이 경우도 직전 내용이 그대로 남는다."""
        return getattr(self.content_producer, "rejected_count", 0)

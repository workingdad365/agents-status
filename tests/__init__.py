import os

# 테스트 중 실제 레지스트리 조회를 막음. 최신 버전 테스트는 개별적으로 해제함.
os.environ.setdefault("AGENTUP_OFFLINE", "1")

from agentup.i18n import set_language  # noqa: E402

# 기존 테스트는 한국어 문구를 검증하므로 저장 없이 한국어로 고정함. 영문 동작은 test_i18n에서 검증함.
set_language("ko", persist=False)

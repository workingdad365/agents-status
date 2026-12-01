import os

# 테스트 중 실제 레지스트리 조회를 막음. 최신 버전 테스트는 개별적으로 해제함.
os.environ.setdefault("AGENTS_STATUS_OFFLINE", "1")

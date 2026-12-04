# utils/database.py
# 로그인 지속성을 위한 최소 DB 연동. 이름+출생연도(+4자리 PIN)를 키로 사용하는
# 데모용 단순 저장소입니다.
# secrets에 MONGO_URI가 없으면 DB 없이도 앱은 정상 동작하고, 이 경우 세션이 끝나면 데이터가 초기화됩니다.
import logging
import os
import time
import streamlit as st
from pymongo import MongoClient

DB_NAME = "money_levelup"


def _secrets_files_exist() -> bool:
    """설정된 secrets 파일이 실제로 존재하는지 확인한다.
    Streamlit은 secrets.toml이 없는데 st.secrets에 접근하면 화면에 빨간 오류 배너를 띄우기 때문에,
    (catch해도 배너는 이미 찍힌다) 있지도 않은 파일을 건드리지 않도록 먼저 확인한다."""
    try:
        paths = st.config.get_option("secrets.files") or []
    except Exception:
        paths = []
    return any(os.path.exists(p) for p in paths)


def get_secret(name, default=None):
    """secrets.toml 파일이 아예 없는 환경(local 실행, CI 테스트)에서 st.secrets.get()이
    FileNotFoundError를 던져 앱 전체가 죽는 문제를 막는 안전한 조회 함수.

    (기존 코드는 st.secrets.get(...)을 그대로 썼기 때문에, 로컬/CI처럼 secrets 파일이 없는
    곳에서는 'No secrets found' 예외로 첫 화면부터 크래시했다. README에는 'secrets가 없어도
    정상 동작'이라고 적혀 있어 문서와 실제 동작이 달랐던 부분.)
    """
    if _secrets_files_exist():
        try:
            return st.secrets.get(name, default)
        except Exception:
            pass
    # secrets를 st.secrets가 아닌 환경변수로 주입한 경우(배포 설정)도 함께 본다
    return os.environ.get(name, default)


@st.cache_resource
def _connect_mongo(uri: str):
    """연결에 성공했을 때만 캐싱한다. (실패를 캐싱하면 그 뒤로는 재시도 없이 계속 실패 취급된다)"""
    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")  # 연결 즉시 확인
    return client


def get_mongo_client():
    """일시적인 네트워크 문제로 첫 연결이 실패해도, 이후 요청에서 다시 시도할 수 있도록 한다.
    (기존에는 @st.cache_resource가 실패(None)까지 영구 캐싱해서, 앱이 켜져 있는 동안 한 번이라도
    연결에 실패하면 그 뒤 모든 사용자의 데이터가 계속 세션에만 저장되는 문제가 있었다.)"""
    uri = get_secret("MONGO_URI", None)
    if not uri:
        return None
    cache = st.session_state.setdefault("_mongo_retry", {"failed_at": 0})
    if cache["failed_at"] and time.time() - cache["failed_at"] < 30:
        return None
    try:
        return _connect_mongo(uri)
    except Exception as e:
        logging.error(f"[get_mongo_client] 연결 실패: {e}")
        cache["failed_at"] = time.time()
        return None


def _col(name: str):
    client = get_mongo_client()
    if client is None:
        return None
    return client[DB_NAME][name]


def load_doc(collection: str, key: str, default):
    col = _col(collection)
    if col is None:
        return default
    try:
        doc = col.find_one({"_id": key})
        if doc:
            doc.pop("_id", None)
            return doc
        return default
    except Exception as e:
        logging.error(f"[load_doc] {collection}/{key} 로드 실패: {e}")
        return default


def save_doc(collection: str, key: str, data: dict):
    col = _col(collection)
    if col is None:
        return False
    try:
        col.replace_one({"_id": key}, {"_id": key, **data}, upsert=True)
        return True
    except Exception as e:
        logging.error(f"[save_doc] {collection}/{key} 저장 실패: {e}")
        return False


def update_fields(collection: str, key: str, fields: dict) -> bool:
    """문서 전체를 덮어쓰지 않고 일부 필드만 갱신한다.
    (로그인 실패 횟수/잠금처럼 다른 세션이 저장 중인 데이터를 건드리지 않아야 하는 값에 사용)"""
    col = _col(collection)
    if col is None:
        return False
    try:
        col.update_one({"_id": key}, {"$set": fields}, upsert=True)
        return True
    except Exception as e:
        logging.error(f"[update_fields] {collection}/{key} 갱신 실패: {e}")
        return False


def delete_doc(collection: str, key: str) -> bool:
    """문서를 실제로 삭제한다. ('처음부터 다시 시작'처럼 사용자가 명시적으로 동의한 초기화에 사용)
    빈 기본 문서를 덮어쓰는 방식이면, 같은 이름+출생연도로 곧바로 다시 가입할 때
    '이미 기록이 있는 계정'으로 판정돼서 새로 입력한 초기 자금이 무시되기 때문에 삭제로 바꿨다."""
    col = _col(collection)
    if col is None:
        return False
    try:
        col.delete_one({"_id": key})
        return True
    except Exception as e:
        logging.error(f"[delete_doc] {collection}/{key} 삭제 실패: {e}")
        return False


def db_available() -> bool:
    return get_mongo_client() is not None

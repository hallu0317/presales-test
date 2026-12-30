# 작업 규칙

- 테스트의 경로와 파일 이름은 코드에 직접 적지 않고 `config.py`에 둔다. 사용자가 `config.py`나 `config_local.py`에서 바꿀 수 있어야 한다. 방법은 README의 "새 기능을 추가할 때"를 따른다.
- 드라이브 문자를 고정하지 않고 문서함 이름으로 적는다. (`automation/drives.py`)
- `config_local.py`는 PC마다 다른 값이라 커밋하지 않는다. 이전 `config_local.py`도 그대로 동작해야 한다.
- 코드를 고친 뒤 `python -m unittest discover -s unit_tests -t .`를 실행한다.

"""config_local.py의 값을 [설정] 창에서 바꾼다. 바꾼 값만 고치고 나머지 줄과 설명은 그대로 둔다."""
import ast
import os
from pathlib import Path


def literal(value) -> str:
    """파이썬 코드로 적은 값. 경로는 견본처럼 r"..."로 적는다."""
    if isinstance(value, str) and "\\" in value and '"' not in value and not value.endswith("\\") and value.isprintable():
        return f'r"{value}"'
    return repr(value)


def updated(text: str, values: dict) -> str:
    """config_local.py의 내용(text)에서 values의 이름만 바꾼 새 내용. 없는 이름은 끝에 추가한다."""
    lines = text.encode("utf-8").splitlines(keepends=True)      # ast의 칸 번호는 UTF-8 바이트 기준이다.
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    places = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            places[node.targets[0].id] = node.value             # 같은 이름이 여러 번 있으면 마지막 값이 쓰인다.
    data, added = text.encode("utf-8"), []
    for name in sorted(values, key=lambda n: -places[n].lineno if n in places else 0):      # 아래에서부터 바꿔야 위치가 밀리지 않는다.
        if name in places:
            node = places[name]
            begin, end = starts[node.lineno - 1] + node.col_offset, starts[node.end_lineno - 1] + node.end_col_offset
            data = data[:begin] + literal(values[name]).encode("utf-8") + data[end:]
        else:
            added.append(f"{name} = {literal(values[name])}\n")
    result = data.decode("utf-8")
    if added:
        result = result.rstrip("\n") + "\n\n# [설정] 창에서 추가한 값\n" + "".join(added)
    space = {}
    exec(compile(result, "config_local.py", "exec"), space)     # 저장하기 전에 읽히는지, 값이 맞는지 확인한다.
    wrong = [name for name, value in values.items() if space.get(name) != value]
    if wrong:
        raise ValueError(f"값을 바꾸지 못함: {', '.join(wrong)}")
    return result


def save(path: Path, values: dict) -> None:
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    new = updated(text, values)
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(new, encoding="utf-8")
    os.replace(draft, path)             # 쓰는 도중에 꺼져도 이전 설정이 남는다.

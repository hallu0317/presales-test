"""UI Automation 도우미: ClouDoc의 새 화면(WPF)과 Edge 웹 페이지의 요소를 찾고 누른다.

요소는 고유 이름(AutomationId)이나 표시된 글자로만 찾는다. 좌표를 추측하지 않는다.
"""
import re

VALUE, NAME, CONTROL_TYPE = 30045, 30005, 30003
AUTOMATION_ID, CLASS_NAME, IS_PASSWORD = 30011, 30012, 30019
IS_ENABLED, IS_OFFSCREEN = 30010, 30022
TREE_SUBTREE = 7  # 창 자신 + 모든 하위 요소


def normalize(text: str) -> str:
    """띄어쓰기 차이를 무시하고 비교하기 위해 공백을 모두 없앤다."""
    return re.sub(r"\s+", "", text or "")


def label_pattern(label: str):
    """'다음'이 '다음(N)', '다음(_N)...' 과 일치하는 정규식. 글자 전체가 맞아야 한다."""
    return re.compile(re.escape(normalize(label)) + r"(\(_?\w\))?(\.\.\.|…)?")


def snapshot(handle: int) -> list[dict]:
    """창의 모든 요소를 한 번에 읽는다. (화면 감시용, 요소마다 읽는 것보다 훨씬 빠르다)"""
    from pywinauto.uia_defines import IUIA
    iuia = IUIA()
    request = iuia.iuia.CreateCacheRequest()
    for prop in (VALUE, NAME, CONTROL_TYPE, AUTOMATION_ID, CLASS_NAME, IS_PASSWORD,
                 IS_ENABLED, IS_OFFSCREEN):
        request.AddProperty(prop)
    request.TreeScope = TREE_SUBTREE
    root = iuia.iuia.ElementFromHandleBuildCache(handle, request)
    found, stack = [], [(root, 0)]
    while stack:
        element, depth = stack.pop()
        get = element.GetCachedPropertyValue
        password = bool(get(IS_PASSWORD))
        found.append({"depth": depth, "name": get(NAME) or "", "id": get(AUTOMATION_ID) or "",
                      "class": get(CLASS_NAME) or "",
                      "type": iuia.known_control_type_ids.get(get(CONTROL_TYPE), "?"),
                      "value": "(비밀번호 - 기록 안 함)" if password else str(get(VALUE) or ""),
                      "enabled": bool(get(IS_ENABLED)), "offscreen": bool(get(IS_OFFSCREEN))})
        children = element.GetCachedChildren()
        if children:
            stack.extend((children.GetElement(i), depth + 1)
                         for i in reversed(range(children.Length)))
    return found


# --- 찾기 ---
def only(items: list):
    """정확히 하나일 때만 돌려준다. 여러 개면 어느 것인지 추측하지 않고 None."""
    return items[0] if len(items) == 1 else None


def window(handle: int):
    from pywinauto import Desktop
    return Desktop(backend="uia").window(handle=handle).wrapper_object()


def elements(root, *control_types) -> list:
    """root(창 번호 또는 요소) 안의 보이는 요소들. 화면이 바뀌는 중이면 빈 목록."""
    try:
        base = window(root) if isinstance(root, int) else root
        found = base.descendants()
    except Exception:
        return []
    result = []
    for item in found:
        try:
            if ((not control_types or item.element_info.control_type in control_types)
                    and item.is_visible()):
                result.append(item)
        except Exception:  # 읽는 사이에 사라진 요소
            continue
    return result


def name_of(element) -> str:
    try:
        return (element.element_info.name or "").strip()
    except Exception:
        return ""


def texts(root) -> list[str]:
    """화면에 표시된 글자들. 입력란의 값은 읽지 않는다."""
    return list(dict.fromkeys(n for n in map(name_of, elements(root, "Text")) if n))


def by_id(root, automation_id: str):
    """AutomationId로 요소를 찾는다. 정확히 하나가 아니면 None."""
    return only([i for i in elements(root) if i.element_info.automation_id == automation_id])


def button(root, label: str, *control_types):
    """표시된 글자로 누를 수 있는 버튼을 찾는다. 정확히 하나가 아니면 None."""
    pattern = label_pattern(label)
    return only([i for i in elements(root, *(control_types or ("Button",)))
                 if i.is_enabled() and pattern.fullmatch(normalize(name_of(i)))])


def option(root, control_type: str, label: str):
    """라디오 버튼이나 체크박스를 글자로 찾는다. 정확히 하나가 아니면 None.

    글자가 버튼 이름에 없고 옆에 따로 표시되는 화면도 있으므로,
    글자와 같은 줄에 있는 버튼까지 확인한다.
    """
    wanted, items = normalize(label), elements(root)
    options = [i for i in items if i.element_info.control_type == control_type]
    found = [o for o in options if wanted in normalize(name_of(o))
             or any(wanted in normalize(t) for t in texts(o))]
    if not found:
        for text in items:
            if text.element_info.control_type == "Text" and wanted in normalize(name_of(text)):
                middle = text.rectangle().mid_point().y
                found += [o for o in options
                          if o.rectangle().top <= middle <= o.rectangle().bottom and o not in found]
    return only(found)


# --- 조작 (UI Automation 명령. 마우스를 움직이지 않는다) ---
def press(element) -> None:
    element.iface_invoke.Invoke()


def is_checked(element) -> bool:
    return element.iface_toggle.CurrentToggleState == 1


def set_checked(element) -> None:
    if not is_checked(element):
        element.iface_toggle.Toggle()


def is_selected(element) -> bool:
    return bool(element.iface_selection_item.CurrentIsSelected)


def select(element) -> None:
    element.iface_selection_item.Select()


def set_value(element, value: str) -> None:
    element.iface_value.SetValue(value)

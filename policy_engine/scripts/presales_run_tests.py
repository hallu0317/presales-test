"""자동 테스트 실행. ClouDoc 에 신청자로 로그인한 PC 에서 돈다. 정책은 바꾸지 않는다.

    python scripts/presales_run_tests.py <프로젝트 폴더> [테스트 번호 ...]     같은 PC 에서(도구 화면이 부른다)
    python scripts/presales_run_tests.py --plan plan.json                      다른 PC 에서(실행 묶음의 bat 이 부른다)
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]


def main(argv: list[str]) -> int:
    import ctypes

    from cloudoc_e2e.config import load_settings
    from cloudoc_e2e.core.locators import LocatorRepository
    from cloudoc_e2e.presales import runner
    from cloudoc_e2e.presales.pc_ops import Pc
    from cloudoc_e2e.presales.project import Project, ProjectError

    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 배율이 다른 화면에서도 창 위치와 캡처가 맞게
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    alone = argv[:1] == ["--plan"]
    try:
        if alone:
            plan, out, flag = json.loads(Path(argv[1]).read_text(encoding="utf-8")), ROOT / "결과" / stamp, ROOT / runner.STOP
        else:
            p = Project.load(Path(argv[0]))
            plan, out, flag = runner.plan_of(p, argv[1:]), p.folder / runner.RUNS / stamp, p.folder / runner.RUNS / runner.STOP
        flag.unlink(missing_ok=True)
        pc = Pc(load_settings(str(ROOT / "config" / "settings.yaml")), LocatorRepository.from_file(ROOT / "config" / "locators" / "cloudoc_windows.yaml"))
        if not alone:
            print(f"폴더: {out}", flush=True)
        got = runner.run(plan, pc, out, Path.home() / "Documents" / "ClouDoc_자동테스트", lambda t: print("진행: " + t, flush=True), flag.exists)
    except (ProjectError, runner.RunError) as exc:
        print(f"오류: {exc}", flush=True)
        return 1
    if got["stopped"]:
        print("오류: " + got["stopped"], flush=True)
    if alone:
        z = runner.pack(Path(got["saved_to"]), Path(got["saved_to"]).parent / f"자동테스트_결과_{stamp}.zip")
        print(f"결과 파일: {z}\n이 파일을 프리세일즈 도구의 '4 테스트 결과'에서 가져오세요.")
    else:
        print("폴더: " + got["saved_to"], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

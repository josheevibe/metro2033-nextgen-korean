# Metro 2033 Redux (Next-Gen Update) 한글패치 (`v2`)

**Metro 2033 Redux 넥스트젠(Next-Gen) 업데이트** 이후 기존 2015년 구버전 한글패치 적용 시 게임이 즉시 종료(크래시)되는 문제를 해결한 **무의존성 오픈소스 자동 패처 & 한국어 로컬라이제이션 패치(`v2`)** 입니다.

---

## 주요 특징 및 `v2` 변경점

1. **원본 게임 바이너리 무포함 & 향후 핫픽스 영구 호환**
   - 저작권 문제가 발생할 수 있는 게임 원본 `content.vfx`나 `config.bin` 통파일을 저장소에 포함하지 않습니다.
   - 외부 라이브러리(`pip install`) 없이 **Python 3.10+ 표준 라이브러리 내장 스트리밍 LZ4 디코더**만으로 로컬에 설치된 `content.vfx`와 `content00.vfs0`를 직접 읽어 즉석에서 병합·패치합니다.
   - 추후 게임 업데이트로 마스터 GUID나 패키지 인덱스가 다시 변경되더라도 그대로 호환됩니다.

2. **`v1` 수동 배포본 대비 개선 사항 (`v2`)**
   - **난이도 및 시스템 안내 한글 복원**: 영문으로 회귀하거나 따옴표가 깨지던 `생존(서바이벌)` / `용맹(스파르탄)` 플레이 방식 설명(`sur_mode_dsc`, `acton_mode_dsc`) 및 자동 저장 안내문 한글 복원.
   - **넥스트젠 신규 UI 33종 전원 한국어 번역**: `업스케일링 방식`, `NVIDIA DLSS`, `AMD FSR`, `4A TSR`, `SSGI`, `전력 최적화`, `세이브 데이터 손상 안내`, 첫 실행 `EULA / 원격 측정 데이터 동의`, `Deep Silver 계정(DSA) / PROS` 안내문 추가 번역.
   - **글리프 UV 충돌 원천 제거 & 14개 에셋 완전 동기화**: `1024x1024` 한글 비트맵 시트 하단 영역과 겹쳐 크레딧·약관에서 한글 조각으로 깨져 나오던 유럽어 악센트·특수 따옴표를 정화하고, 누락되어 있던 `font_metro_for_map_us.bin`까지 총 14개 에셋을 완벽 동기화.

3. **규명된 4A 엔진(Next-Gen) VFS 바이너리 규격 반영**
   - `content.vfx`: 엔트리 파일명 `xor_key = zlib.crc32(name) & 0xFF` 해시 규격 무손실 직렬화.
   - `content2033_KOR_NG.vfs0`: 넥스트젠 컨테이너 규격(`8B 선두 페이로드 헤더` + 에셋 블록 + `24B 마스터 GUID 트레일러`).
   - `content/config.bin` (`0xfa8eea67` = `fonts_us.bin`): 22바이트 중첩 CConfig 서브청크 헤더(`<BIIIIBI`) 재계산 및 콘솔·PS5·Xbox 컨트롤러 아이콘 슬롯 순정 보존.
   - `content/localization/stable_us.lng`: UTF-16LE 코드북(`2,462자`) 및 널 바이트 회피용 255진법 2바이트 문자 인코딩(`0xE0..`).

---

## 설치 방법

### 방법 A. 자동 패처 스크립트 실행 (권장 — 버전 무관 호환)
외부 패키지 설치 없이 Python 3.10 이상이 설치된 Windows / SteamOS / Linux 환경에서 즉시 동작합니다.

```bash
# 1. 자동 경로 탐색 및 한글패치 적용 (순정 content.vfx는 content.vfx.vanilla.bak으로 자동 백업)
python3 patch_metro_kor.py

# 2. 게임 설치 폴더를 직접 지정할 경우
python3 patch_metro_kor.py --game-dir "/path/to/Metro 2033 Redux"

# 3. 현재 패치 적용 상태 확인
python3 patch_metro_kor.py --status

# 4. 순정 상태로 완전 복원 (언패치)
python3 patch_metro_kor.py --restore

# 5. 수동 덮어쓰기용 프리빌트 압축본(.zip) 추출
python3 patch_metro_kor.py --export-zip ./dist/Metro2033-NextGen-Korean-v2.zip
```

> Windows에서 `python3` 대신 `python` 명령어를 사용하는 경우 `python patch_metro_kor.py`로 실행하세요.

### 방법 B. Releases 프리빌트 압축파일 수동 설치
1. **Releases** 페이지에서 `Metro2033-NextGen-Korean-v2.zip`을 다운로드합니다.
2. 게임 설치 폴더(`...\Steam\steamapps\common\Metro 2033 Redux\`)의 원본 `content.vfx`를 백업한 뒤, 압축파일 안의 `content.vfx`와 `content2033_KOR_NG.vfs0` 두 파일을 덮어씁니다.
*(향후 스팀 게임 업데이트로 실행이 안 될 경우 스팀 무결성 검사 후 **방법 A**의 `patch_metro_kor.py`를 실행하면 새 빌드에 맞춰 즉시 재생성됩니다.)*

---

## 크레딧 및 라이선스
- **패처 코드 (`patch_metro_kor.py`)**: [MIT License](./LICENSE)
- **원본 한국어 번역 및 비트맵 폰트 에셋 (`assets/fonts/*.1024`)**: 2015 메트로 2033 리덕스 한글패치 제작팀 (`oldgamelove.tistory.com/464` 배포본 기반)
- **넥스트젠 VFS 역분석·자동 패처 개발 및 신규 UI 33종 번역 보완**: `v1` / `v2` Next-Gen 패치 작업본

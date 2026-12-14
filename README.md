# ADOZ 백엔드 (FastAPI)

팀플 회의록 → AI 할 일 배정 → 기여도 측정 → PDF 리포트

## 실행
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # DATABASE_URL, OPENAI_API_KEY 입력 (AI 키가 없으면 규칙 기반 폴백으로 동작)
uvicorn app.main:app --reload
```
- DB는 MySQL 8. 처음 한 번 MySQL Workbench 등에서 생성 (테이블은 서버 시작 시 자동 생성. **이미 있는 DB에 새 컬럼이 필요하면 서버가 시작할 때 자동으로 추가**하므로 DB를 지우고 다시 만들 필요 없음)
  ```sql
  CREATE DATABASE adoz CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
  CREATE USER 'adoz'@'localhost' IDENTIFIED BY '비밀번호';
  GRANT ALL PRIVILEGES ON adoz.* TO 'adoz'@'localhost';
  ```
- API 문서(Swagger): http://localhost:8000/docs  ← 프론트 팀원에게 이 주소 공유
- 테스트: `python -m pytest -q`

## 시연용 데모 데이터
```bash
python scripts/seed_demo.py --reset   # 서버를 끈 상태에서 실행. --reset은 기존 DB 데이터를 모두 지움
```
- 팀 1개, 팀원 4명, 최근 4주간 회의록 4개(실제 AI 분석), 할 일 진행/완료, 업로드, 기여도 타임라인 생성
- 로그인: `dain@adoz.kr`(팀장), `hajun@adoz.kr`, `seoyeon@adoz.kr`, `minjae@adoz.kr` / 비밀번호 `adoz1234!`

## 핵심 흐름
1. `POST /auth/register`, `POST /auth/login` → Bearer 토큰
2. `POST /teams` → 초대 코드 / 팀원은 `POST /teams/join`
3. `POST /teams/{id}/meetings` : 회의록(`이름: 내용` 줄 형식) → 요약 + 할 일 **초안**(DRAFT)
4. 초안 수정 `PATCH /tasks/{id}` (AI가 놓친 일은 `POST /teams/{id}/tasks` + `meeting_id`로 초안 추가)
   → `POST /meetings/{id}/confirm` 으로 확정·배정·알림
5. `GET /me/tasks`, `PATCH /tasks/{id}` (status: TODO/DOING/DONE), `POST /tasks/{id}/uploads`
6. **완료 승인**: 담당자가 DONE으로 바꾸면 `REVIEW`(승인 대기) → 다른 팀원이 `POST /tasks/{id}/approve` 해야 DONE·기여도 반영
   (`POST /tasks/{id}/reject` + `{"reason"}` 은 DOING으로 되돌림). 마감 준수는 제출 시각 기준, 1인 팀은 바로 DONE
7. `GET /teams/{id}/contributions` (+ `/history`, 시각은 UTC)
8. `POST /teams/{id}/report` → PDF

## 그 밖의 API
- 가입 이메일 인증: `POST /auth/register` → `POST /auth/email-code`(인증번호 메일, 항상 204) → `POST /auth/email-code/verify`
  (`{"email","code"}` → 200, 틀리면 400 / 만료·5회 오답이면 410). `.env`의 `EMAIL_VERIFICATION_REQUIRED=true`로 켜면 인증 전 로그인이 403.
  기본값은 꺼짐(프론트 연결 전에도 기존처럼 가입 즉시 로그인)
- 구글 로그인: `POST /auth/oauth/google` `{"id_token"}` → `{"access_token","token_type","is_new"}`. `.env`에 `GOOGLE_CLIENT_ID` 필요
  (프론트가 쓰는 OAuth 클라이언트 ID와 같아야 함). 애플은 501(미지원)
- 초대: `GET /invites/{code}`(로그인 전 미리보기), 팀 정원 8명(초과 403)·초대 코드 7일 만료(410)·`POST /teams/{id}/invite-code/renew`(재발급),
  검색 `GET /users/search` → `POST /teams/{id}/invites` → 받은 사람 `GET /me/invites`, `/me/invites/{id}/accept|decline`
- 프로필: `PATCH /me`(캐릭터), `PATCH /teams/{id}/members/{user_id}`(역할 설명), 팀 `subject`(교과목)
- 회의록: `POST /meetings/preview`(저장 없는 실시간 미리보기), `POST /meetings/{id}/agree`(배분 동의), `confirmed_at`
- 할 일: `category`·`description`·`progress`(0~100), `PATCH`의 `reroll`(룰렛 다시 돌리기, 할 일마다 1번)
- 코멘트: `GET·POST /teams/{id}/comments`, 기여도에 `feedback_count`·`feedback_share`·`ai_comment`
- 모든 일시는 `Z`로 끝나는 UTC
- 비밀번호 재설정: `POST /auth/password-reset`(인증번호 메일 발송, 항상 204) → `POST /auth/password-reset/confirm`
  (`{"email","code","new_password"}`, 틀리면 400 / 만료·5회 오답이면 410 / 재전송은 60초 간격, 아니면 429).
  메일은 `.env`의 `SMTP_*`로 발송하고, 비워두면 서버 로그에 인증번호가 찍힘(개발용)
- 할 일: `POST /teams/{id}/tasks`(회의 밖 할 일 추가, 팀원은 본인에게만·팀장은 누구에게나), `GET /tasks/{id}`, `DELETE /tasks/{id}`
- 자료: `GET /tasks/{id}/uploads`, `GET /uploads/{id}/file`(원본 다운로드)
- 회의록: `DELETE /meetings/{id}`(작성자·팀장, 초안은 함께 삭제되고 확정된 할 일은 유지)
- 팀: `PATCH /teams/{id}`(이름·마감일, 팀장), `POST /teams/{id}/leader`(팀장 위임),
  `DELETE /teams/{id}/members/{user_id}`(나가기·내보내기, 끝나지 않은 할 일은 미배정으로)

## 배포 (Railway)
1. GitHub 레포의 `main`을 Railway 프로젝트에 연결하고, 같은 프로젝트에 **MySQL** 서비스를 추가
2. 백엔드 서비스 **Settings → Deploy → Custom Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
3. 백엔드 서비스 **Variables**: `DATABASE_URL=${{MySQL.MYSQL_URL}}` (`mysql://` 형태 그대로 가능), `SECRET_KEY`(새로 생성),
   `OPENAI_API_KEY`·`OPENAI_MODEL`·`OPENAI_BASE_URL`·`AI_PROVIDER`, `SMTP_*`, `EMAIL_VERIFICATION_REQUIRED`, `GOOGLE_CLIENT_ID`
4. **Settings → Networking → Generate Domain** 으로 받은 `https://….up.railway.app` 이 프론트가 쓸 Base URL
- Python 버전은 `.python-version`(3.13)으로 고정. `.env`는 레포에 올리지 말고 Variables에만 입력
- 업로드 파일(`STORAGE_DIR`)은 기본적으로 재배포하면 사라짐 → 유지하려면 Volume을 붙이고 `STORAGE_DIR`을 그 경로로 지정

## 구조
```
app/
  main.py            앱/스케줄러(매일 REMINDER_HOUR시 마감 알림)
  models.py          DB 모델        schemas.py  요청/응답
  routers/           auth, users, teams, invites, meetings, tasks, comments, reports(기여도·PDF)
  migrate.py         시작 시 기존 DB에 새 컬럼 자동 추가
  services/
    ai.py            OpenAI 분석(JSON 스키마 강제) + 규칙 기반 폴백 + 코멘트
    ai_comments.py   팀원별 AI 코멘트 캐시 (수치가 바뀔 때만 다시 생성)
    google_auth.py   구글 ID 토큰 검증
    email_code.py    이메일 인증번호 발급·검증 / mailer.py  SMTP 발송
    parser.py        화자 분리 / 이름 매칭 / '금요일까지' 같은 기한 파싱
    contribution.py  기여도 계산 (발언 0.3 / 할 일 0.4 / 업로드 0.3, 가중치는 .env로 조정)
    notifications.py 마스코트 멘트 + 푸시 연동 지점(send_push)
    report.py        PDF 생성 (NanumGothic 임베딩)
```

## 기여도 계산 방식
- 발언: 팀 내 발언 글자 수 비율 / 업로드: 업로드 문서 글자 수 비율
- 할 일: 난이도(1~3) 가중치 × (기한 내 완료 1.0 / 지각 0.5)의 팀 내 비율
- 데이터가 없는 항목은 가중치에서 제외 후 재정규화, 총합은 항상 100%

## 남은 작업 (TODO)
- FCM 실제 연동 (`services/notifications.send_push`)
- 음성 → 텍스트(STT) 회의 녹음: 화자 분리가 필요해 보류 (텍스트 변환만은 Groq Whisper로 추가 가능)
- 애플 로그인 (유료 Apple Developer 가입·HTTPS 도메인 필요)
- Alembic 마이그레이션(현재는 create_all + 컬럼 자동 추가), CORS 도메인 제한, SECRET_KEY 교체
- 업로드 파일 형식 확장(hwp 등)

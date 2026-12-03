"""Visible, persistent TikTok browser uploader. One JSON job on stdin.
Never retries a submission whose result is unknown. No cookie extraction.
"""
import json
from pathlib import Path
import sys


def emit(status, **extra):
    print(json.dumps({'status': status, **extra}, ensure_ascii=False), flush=True)


def wait_for_login(page, timeout_error):
    """No overall deadline for a human sign-in. Closing the page cancels it."""
    while not page.is_closed():
        try:
            page.get_by_role('button', name='Select videos', exact=True).wait_for(timeout=30000)
            return
        except timeout_error:
            continue
    raise RuntimeError('Окно TikTok закрыто пользователем')


def upload(job):
    from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout
    profile = Path(job['profile'])
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    submitted = False
    with sync_playwright() as runtime:
        context = runtime.chromium.launch_persistent_context(str(profile), headless=False,
                                                            locale='en-US', timezone_id=job['timezone'])
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto('https://www.tiktok.com/tiktokstudio/upload', wait_until='domcontentloaded')
            try:
                page.get_by_role('button', name='Select videos', exact=True).wait_for(timeout=30000)
            except BrowserTimeout:
                emit('needs_login', message='Войдите в TikTok в открытом окне. После входа загрузка продолжится.')
                wait_for_login(page, BrowserTimeout)
            emit('uploading', message='Загрузка видео в TikTok')
            with page.expect_file_chooser() as chooser:
                page.get_by_role('button', name='Select videos', exact=True).click()
            chooser.value.set_files(job['video'])
            caption = page.get_by_role('combobox').first
            caption.wait_for(timeout=120000)
            tip = page.get_by_role('button', name='Got it', exact=True)
            if tip.is_visible():
                tip.click()
            caption.fill(job['caption'])
            if job.get('cover'):
                page.get_by_text('Edit cover', exact=True).click()
                with page.expect_file_chooser() as chooser:
                    page.get_by_role('button', name='Upload cover image', exact=True).click()
                chooser.value.set_files(job['cover'])
                page.get_by_role('button', name='Save', exact=True).click()
                page.get_by_text('Edit cover', exact=True).wait_for()
            action = 'Post' if job['mode'] == 'publish_now' else 'Save draft'
            button = page.get_by_role('button', name=action, exact=True)
            # Wait for actual upload readiness, not a guessed duration.
            from playwright.sync_api import expect
            expect(button).to_be_enabled(timeout=600000)
            # Parent persists this marker before the irreversible click.
            emit('submitting', message='Отправка команды TikTok; повторная отправка заблокирована')
            if sys.stdin.readline().strip() != 'SUBMIT_RECORDED':
                raise RuntimeError('Submission was not durably recorded')
            submitted = True
            button.click()
            # A click is not evidence of success. Verify navigation to content list.
            page.wait_for_url('**/tiktokstudio/content**', timeout=900000)
            emit('published' if job['mode'] == 'publish_now' else 'draft_saved', url=page.url,
                 message='TikTok открыл список материалов после сохранения')
        except Exception as exc:
            emit('uncertain' if submitted else 'failed', message=(
                'Результат отправки не подтверждён. Проверьте TikTok перед повтором.' if submitted else
                'Загрузка остановлена. Проверьте окно TikTok: вход, проверку безопасности или изменение формы.'))
            return 1
        finally:
            context.close()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(upload(json.loads(sys.stdin.readline())))
    except ImportError:
        emit('failed', message='Установите браузерный модуль: scripts/setup-browser.sh')
        sys.exit(1)

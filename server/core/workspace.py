"""Read-only local workspace routes. All native actions use the existing MCP tools."""
from pathlib import Path
import secrets

from starlette.responses import HTMLResponse, FileResponse, JSONResponse

from core.journal import get_journal


UI = Path(__file__).resolve().parents[1] / 'ui'


def allowed(request):
    """Keep the local operational UI bound to its own loopback origin."""
    if request.url.hostname not in {'localhost', '127.0.0.1', '[::1]', '::1'}:
        return False
    origin = request.headers.get('origin')
    return not origin or origin == str(request.base_url).rstrip('/')


def register_workspace(mcp):
    @mcp.custom_route('/studio', methods=['GET'])
    async def studio(request):
        if not allowed(request):
            return JSONResponse({'error': 'Local origin required'}, status_code=403)
        nonce = secrets.token_hex(20)
        html = (UI / 'studio.html').read_text(encoding='utf-8').replace('<html lang="zh-CN">', f'<html lang="zh-CN" data-frame-nonce="{nonce}">')
        return HTMLResponse(html, headers={
            'Content-Security-Policy': f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src data:; frame-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store',
            'Referrer-Policy': 'no-referrer'})

    @mcp.custom_route('/studio/assets/{name}', methods=['GET'])
    async def asset(request):
        names = {'studio.js', 'replay.js', 'studio.css'}
        if not allowed(request) or request.path_params['name'] not in names:
            return JSONResponse({'error': 'Unknown asset'}, status_code=404)
        return FileResponse(UI / request.path_params['name'], headers={
            'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})

    @mcp.custom_route('/studio/replay', methods=['GET'])
    async def replay(request):
        if not allowed(request):
            return JSONResponse({'error': 'Local origin required'}, status_code=403)
        from core.replay import frames_for_rows
        try:
            session_id = request.query_params.get('session_id', '')
            frames = frames_for_rows(get_journal().committed(session_id))
            return JSONResponse({'frames': frames}, headers={'Cache-Control': 'no-store'})
        except Exception as exc:
            return JSONResponse({'error': str(exc)}, status_code=409)

from pathlib import Path

path = Path('/opt/amd-dashboard/static/app.js')
text = path.read_text()
text = text.replace(
    "<img src=\"${esc(src)}\" alt=\"\" loading=\"lazy\" onerror=\"this.remove();this.parentElement.classList.add('missing')\" />",
    "<img src=\"${esc(src)}\" alt=\"\" loading=\"lazy\" decoding=\"async\" onerror=\"this.parentElement?.classList.add('missing');this.remove()\" />",
)
text = text.replace("&size=320` : '';", "&size=160` : '';")
path.write_text(text)

index = Path('/opt/amd-dashboard/static/index.html')
html = index.read_text()
html = html.replace('/app.js?v=2026050402', '/app.js?v=2026050403')
index.write_text(html)
print('album cover error handler patched')

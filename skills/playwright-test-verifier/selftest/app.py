"""A small app for the self-test: a user list, a form and an API. localhost only."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html><meta charset=utf-8><title>Users</title>
<h1>Users</h1>
<form id=f><label>Name <input id=name></label><label>Email <input id=email></label>
<button id=save type=button>Save</button><button id=quick type=button>Quick save</button></form>
<p id=msg role=status></p><ul id=list></ul>
<script>
const $ = id => document.getElementById(id);
async function load() {
  const r = await fetch('/api/users');
  if (!r.ok) { $('msg').textContent = 'Load error'; return; }
  $('list').innerHTML = '';
  for (const u of (await r.json()).users) {
    const li = document.createElement('li'); li.textContent = u.name; $('list').append(li);
  }
}
async function send() {
  return fetch('/api/users', {method: 'POST', headers: {'content-type': 'application/json'},
    body: JSON.stringify({name: $('name').value, email: $('email').value})});
}
$('save').onclick = async () => {
  if (!$('name').value) { $('msg').textContent = 'Name is required'; return; }
  const r = await send();
  $('msg').textContent = r.ok ? 'Saved' : 'Server error';
  if (r.ok) await load();
};
// design bug: the message shows up without waiting for the server's answer
$('quick').onclick = () => { $('msg').textContent = 'Saved'; send(); };
load();
</script>"""


def make_server():
    users = [{"id": 1, "name": "Anna"}, {"id": 2, "name": "Boris"}]

    class H(BaseHTTPRequestHandler):
        def reply(self, code, body, ctype="application/json"):
            data = body.encode()
            self.send_response(code)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/":
                self.reply(200, PAGE, "text/html; charset=utf-8")
            elif self.path == "/api/users":
                self.reply(200, json.dumps({"users": users}))
            else:
                self.reply(404, "{}")

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            users.append({"id": len(users) + 1, "name": body["name"]})
            self.reply(201, "{}")

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer(("127.0.0.1", 0), H)

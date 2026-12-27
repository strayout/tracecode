use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use tauri::{Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

struct SidecarState(Mutex<Option<CommandChild>>);

// Only allow the loopback endpoints listed in the WebView CSP.
fn backend_port() -> u16 {
    static PORT: OnceLock<u16> = OnceLock::new();
    *PORT.get_or_init(|| {
        match std::env::var("TRACECODE_DESKTOP_PORT").as_deref() {
            Ok("18799") => return 18799,
            Ok("18800") => return 18800,
            _ => {}
        }
        // A previous TraceCode process can serve the new page without the
        // matching API. Keep it alive, but bind this window to its own sidecar.
        [8799, 18799, 18800]
            .into_iter()
            .find(|port| probe(*port) != Some(false))
            .unwrap_or(18800)
    })
}

#[tauri::command]
async fn pick_directory(app: tauri::AppHandle) -> Option<String> {
    let picked = app.dialog().file().blocking_pick_folder();
    picked.map(|p| p.to_string())
}

#[tauri::command]
fn sidecar_status() -> bool {
    probe(backend_port()) == Some(true)
}

fn probe(port: u16) -> Option<bool> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(350)) {
        Ok(s) => s,
        Err(_) => return None,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(600)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(350)));
    if write!(
        stream,
        "GET /api/health HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\r\n"
    )
    .is_err()
    {
        return Some(false);
    }
    Some(is_tracecode_response(stream))
}

// Uvicorn closes this connection after the health JSON. Headers and body
// can arrive in separate reads, even over loopback.
fn is_tracecode_response(reader: impl Read) -> bool {
    const LIMIT: u64 = 64 * 1024;
    let mut bytes = Vec::new();
    if reader.take(LIMIT + 1).read_to_end(&mut bytes).is_err() || bytes.len() as u64 > LIMIT {
        return false;
    }
    let Ok(response) = std::str::from_utf8(&bytes) else {
        return false;
    };
    let Some((headers, body)) = response.split_once("\r\n\r\n") else {
        return false;
    };
    let mut status = headers
        .lines()
        .next()
        .unwrap_or_default()
        .split_whitespace();
    if !matches!(status.next(), Some("HTTP/1.1" | "HTTP/1.0")) || status.next() != Some("200") {
        return false;
    }
    let Ok(data) = serde_json::from_str::<serde_json::Value>(body) else {
        return false;
    };
    data["service"] == "tracecode"
        && data["status"] == "ok"
        && data["model_profiles"] == true
        && data["dynamic_escalation"] == true
}

#[cfg(test)]
mod tests {
    use super::*;

    const HEAD: &[u8] = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n";
    const BODY: &[u8] = br#"{"service": "tracecode", "status":"ok", "model_profiles":true, "dynamic_escalation":true}"#;

    #[test]
    fn reads_split_response() {
        assert!(is_tracecode_response(HEAD.chain(BODY)));
    }

    #[test]
    fn rejects_other_services_and_invalid_responses() {
        assert!(!is_tracecode_response(HEAD.chain(
            br#"{"service":"tracecode","status":"ok","model_profiles":true}"#.as_slice()
        )));
        assert!(!is_tracecode_response(HEAD.chain(
            br#"{"service": "tracecode", "status":"ok"}"#.as_slice()
        )));
        assert!(!is_tracecode_response(
            HEAD.chain(br#"{"status":"ok"}"#.as_slice())
        ));
        assert!(!is_tracecode_response(HEAD.chain(&BODY[..12])));
        assert!(!is_tracecode_response(
            b"HTTP/1.1 2000 OK\r\n\r\n".as_slice().chain(BODY)
        ));
        assert!(!is_tracecode_response(
            HEAD.chain(BODY).chain(std::io::repeat(b' '))
        ));
    }
}

fn spawn_backend_if_needed(app: &tauri::AppHandle) {
    if sidecar_status() {
        return;
    }
    let cmd = match app.shell().sidecar("tracecode-server") {
        Ok(c) => c.args([
            "--host",
            "127.0.0.1",
            "--port",
            &backend_port().to_string(),
            "--enable-mcp",
        ]),
        Err(err) => {
            eprintln!("[tracecode-sidecar] failed to resolve sidecar binary: {err}");
            return;
        }
    };
    match cmd.spawn() {
        Ok((mut rx, child)) => {
            if let Some(state) = app.try_state::<SidecarState>() {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = Some(child);
                }
            }
            let handle = app.clone();
            tauri::async_runtime::spawn(async move {
                while let Some(event) = rx.recv().await {
                    match event {
                        CommandEvent::Stderr(line) => {
                            let text = String::from_utf8_lossy(&line);
                            eprintln!("[tracecode-sidecar:stderr] {}", text.trim_end());
                        }
                        CommandEvent::Error(err) => {
                            eprintln!("[tracecode-sidecar:error] {err}");
                        }
                        CommandEvent::Terminated(payload) => {
                            if let Some(state) = handle.try_state::<SidecarState>() {
                                if let Ok(mut guard) = state.0.lock() {
                                    guard.take();
                                }
                            }
                            eprintln!(
                                "[tracecode-sidecar] exited (code={:?}, signal={:?})",
                                payload.code, payload.signal
                            );
                        }
                        _ => {}
                    }
                }
            });
        }
        Err(err) => {
            eprintln!("[tracecode-sidecar] failed to spawn sidecar: {err}");
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(
            tauri::plugin::Builder::<_, ()>::new("tracecode-endpoint")
                .js_init_script(format!("window.__TRACECODE_PORT__ = {};", backend_port()))
                .build(),
        )
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(SidecarState(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![pick_directory, sidecar_status])
        .setup(|app| {
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                spawn_backend_if_needed(&handle);
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building TraceCode desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<SidecarState>() {
                if let Ok(mut guard) = state.0.lock() {
                    if let Some(child) = guard.take() {
                        #[cfg(target_os = "windows")]
                        {
                            use std::os::windows::process::CommandExt;
                            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
                            let pid = child.pid();
                            let _ = std::process::Command::new("taskkill")
                                .args(["/F", "/T", "/PID", &pid.to_string()])
                                .creation_flags(CREATE_NO_WINDOW)
                                .status();
                        }
                        let _ = child.kill();
                    }
                }
            }
        }
    });
}

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

struct SidecarState(Mutex<Option<CommandChild>>);

#[tauri::command]
async fn pick_directory(app: tauri::AppHandle) -> Option<String> {
    let picked = app.dialog().file().blocking_pick_folder();
    picked.map(|p| p.to_string())
}

#[tauri::command]
fn sidecar_status() -> bool {
    let addr: SocketAddr = "127.0.0.1:8799".parse().expect("valid loopback address");
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(350)) {
        Ok(s) => s,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(600)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(350)));
    if stream
        .write_all(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:8799\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut buf = [0u8; 2048];
    let n = match stream.read(&mut buf) {
        Ok(n) if n > 0 => n,
        _ => return false,
    };
    let resp = String::from_utf8_lossy(&buf[..n]);
    let status_ok = resp.starts_with("HTTP/1.1 200") || resp.starts_with("HTTP/1.0 200");
    if !status_ok {
        return false;
    }
    let body = resp.split_once("\r\n\r\n").map(|(_, b)| b).unwrap_or(&resp);
    body.contains("\"status\":\"ok\"") || body.contains("\"status\": \"ok\"")
}

fn spawn_backend_if_needed(app: &tauri::AppHandle) {
    if sidecar_status() {
        return;
    }
    let cmd = match app.shell().sidecar("tracecode-server") {
        Ok(c) => c.args(["--host", "127.0.0.1", "--port", "8799", "--enable-mcp"]),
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

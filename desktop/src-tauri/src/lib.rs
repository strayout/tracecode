use std::net::TcpStream;
use std::sync::Mutex;
use std::time::Duration;
use tauri::{Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

struct SidecarState(Mutex<Option<CommandChild>>);

#[tauri::command]
async fn pick_directory(app: tauri::AppHandle) -> Option<String> {
    let picked = app.dialog().file().blocking_pick_folder();
    picked.map(|p| p.to_string())
}

#[tauri::command]
fn sidecar_status() -> bool {
    TcpStream::connect_timeout(
        &"127.0.0.1:8799".parse().unwrap(),
        Duration::from_millis(250),
    )
    .is_ok()
}

fn spawn_backend_if_needed(app: &tauri::AppHandle) {
    if sidecar_status() {
        return;
    }
    if let Ok(cmd) = app.shell().sidecar("tracecode-server") {
        let cmd = cmd.args(["--host", "127.0.0.1", "--port", "8799", "--enable-mcp"]);
        if let Ok((_rx, child)) = cmd.spawn() {
            if let Some(state) = app.try_state::<SidecarState>() {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = Some(child);
                }
            }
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
                        let _ = child.kill();
                    }
                }
            }
        }
    });
}

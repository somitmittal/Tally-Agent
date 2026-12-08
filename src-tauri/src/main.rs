#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpStream;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tauri::{Manager, RunEvent};
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

fn wait_for_server(addr: &str, max_attempts: u32) -> bool {
    for _ in 0..max_attempts {
        if TcpStream::connect(addr).is_ok() {
            return true;
        }
        thread::sleep(Duration::from_millis(250));
    }
    false
}

fn main() {
    let sidecar_child: Arc<Mutex<Option<CommandChild>>> = Arc::new(Mutex::new(None));
    let child_for_setup = Arc::clone(&sidecar_child);
    let child_for_exit = Arc::clone(&sidecar_child);

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            let sidecar = app
                .shell()
                .sidecar("tallybridge-server")
                .expect("failed to locate tallybridge-server sidecar")
                .args(["--host", "127.0.0.1", "--port", "8080"]);

            let (_rx, child) = sidecar.spawn().expect("failed to spawn tallybridge-server");
            if let Ok(mut guard) = child_for_setup.lock() {
                *guard = Some(child);
            }

            let handle = app.handle().clone();
            thread::spawn(move || {
                if wait_for_server("127.0.0.1:8080", 60) {
                    if let Some(win) = handle.get_webview_window("main") {
                        let _ = win.navigate("http://127.0.0.1:8080".parse().unwrap());
                    }
                }
            });

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building TallyBridge AI");

    app.run(move |_app_handle, event| {
        if let RunEvent::Exit = event {
            if let Ok(mut guard) = child_for_exit.lock() {
                if let Some(child) = guard.take() {
                    let _ = child.kill();
                }
            }
        }
    });
}

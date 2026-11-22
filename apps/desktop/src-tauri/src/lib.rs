use std::{
    net::TcpListener,
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::{atomic::{AtomicBool, Ordering}, Arc},
    thread,
    time::Duration,
};
use tauri::{Manager, State};

#[derive(Clone, serde::Serialize)]
struct SidecarConnection {
    base_url: String,
    token: String,
}

struct Supervisor {
    connection: SidecarConnection,
    stop: Arc<AtomicBool>,
}

#[tauri::command]
fn sidecar_connection(state: State<'_, Supervisor>) -> SidecarConnection {
    state.connection.clone()
}

fn find_backend() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../backend")
}

fn choose_port() -> u16 {
    TcpListener::bind(("127.0.0.1", 0)).expect("find an available loopback port").local_addr().unwrap().port()
}

fn launch_sidecar(connection: &SidecarConnection, backend: &PathBuf) -> std::io::Result<Child> {
    let python = std::env::var_os("CLIPFINDER_PYTHON").unwrap_or_else(|| "python".into());
    Command::new(python)
        .args(["-m", "clipfinder.api.app"])
        .current_dir(backend)
        .env("PYTHONPATH", backend)
        .env("CLIPFINDER_HOST", "127.0.0.1")
        .env("CLIPFINDER_PORT", connection.base_url.rsplit(':').next().unwrap_or("0"))
        .env("CLIPFINDER_SESSION_TOKEN", &connection.token)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::inherit())
        .spawn()
}

fn supervise(connection: SidecarConnection, stop: Arc<AtomicBool>) {
    let backend = find_backend();
    while !stop.load(Ordering::SeqCst) {
        match launch_sidecar(&connection, &backend) {
            Ok(mut child) => loop {
                if stop.load(Ordering::SeqCst) {
                    let _ = child.kill();
                    let _ = child.wait();
                    return;
                }
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) => thread::sleep(Duration::from_millis(400)),
                    Err(_) => break,
                }
            },
            Err(error) => eprintln!("Could not start ClipFinder sidecar: {error}"),
        }
        if !stop.load(Ordering::SeqCst) {
            thread::sleep(Duration::from_millis(700));
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let port = choose_port();
    let connection = SidecarConnection {
        base_url: format!("http://127.0.0.1:{port}"),
        token: uuid::Uuid::new_v4().to_string(),
    };
    let stop = Arc::new(AtomicBool::new(false));
    let supervisor = Supervisor { connection: connection.clone(), stop: Arc::clone(&stop) };

    tauri::Builder::default()
        .manage(supervisor)
        .invoke_handler(tauri::generate_handler![sidecar_connection])
        .setup(move |_| {
            let connection = connection.clone();
            let stop = Arc::clone(&stop);
            thread::Builder::new().name("clipfinder-sidecar-supervisor".into()).spawn(move || supervise(connection, stop))?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building ClipFinder")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit | tauri::RunEvent::ExitRequested { .. }) {
                app.state::<Supervisor>().stop.store(true, Ordering::SeqCst);
            }
        });
}

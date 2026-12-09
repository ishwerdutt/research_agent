#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn sanitize_gtk_modules() {
    if let Ok(modules) = std::env::var("GTK_MODULES") {
        let filtered: Vec<&str> = modules
            .split(':')
            .filter(|m| !m.is_empty() && *m != "appmenu-gtk-module")
            .collect();
        if filtered.is_empty() {
            std::env::remove_var("GTK_MODULES");
        } else {
            std::env::set_var("GTK_MODULES", filtered.join(":"));
        }
    }
}

fn main() {
    sanitize_gtk_modules();
    athena_desktop_lib::run();
}

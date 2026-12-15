fn main() {
    if std::env::var_os("CARGO_CFG_WINDOWS").is_none() {
        return;
    }
    println!("cargo:rustc-link-lib=windowsapp");
    cc::Build::new()
        .file("src/msvc_compat.cpp")
        .file("src/microphone_access.cpp")
        // C++/WinRT uses the standard coroutine header in C++20 on current MSVC.
        .flag("/std:c++20")
        .flag("/EHsc")
        .flag("/MT")
        .compile("zhijie_voice_msvc_compat");
}

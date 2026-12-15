use std::ffi::OsStr;
use std::sync::Arc;

use rustls::pki_types::CertificateDer;
use zhijie_relay::control_plane::ControlPlaneValidator;
use zhijie_relay::management::RelayManagementServer;
use zhijie_relay::quic::QuicRelayServer;

fn certificate_chain(
    leaf: Vec<u8>,
    intermediates: Option<&OsStr>,
) -> Result<Vec<CertificateDer<'static>>, &'static str> {
    // TLS 按叶证书、直接签发者、上级签发者的顺序发送，信任根由客户端提供。
    let mut chain = vec![CertificateDer::from(leaf)];
    if let Some(paths) = intermediates {
        for path in std::env::split_paths(paths) {
            if path.as_os_str().is_empty() {
                return Err("RELAY_INTERMEDIATE_PATH_EMPTY");
            }
            let der = std::fs::read(path).map_err(|_| "RELAY_INTERMEDIATE_READ_FAILED")?;
            if der.is_empty() {
                return Err("RELAY_INTERMEDIATE_CERT_EMPTY");
            }
            chain.push(CertificateDer::from(der));
        }
    }
    Ok(chain)
}

#[tokio::main]
async fn main() -> Result<(), String> {
    let base_url = std::env::var("ZHIJIE_CONTROL_PLANE_URL")
        .unwrap_or_else(|_| "http://127.0.0.1:8080".into());
    let management_key = std::env::var("ZHIJIE_RELAY_MANAGEMENT_KEY")
        .map_err(|_| "ZHIJIE_RELAY_MANAGEMENT_KEY is required".to_string())?;
    let revocation_key = std::env::var("ZHIJIE_RELAY_REVOCATION_KEY").ok();
    if revocation_key
        .as_ref()
        .is_some_and(|key| key == &management_key)
    {
        return Err("RELAY_MANAGEMENT_KEYS_MUST_DIFFER".into());
    }
    // blocking Client 必须在运行时外创建和销毁。
    let validator =
        tokio::task::spawn_blocking(move || ControlPlaneValidator::new(base_url, management_key))
            .await
            .map_err(|_| "RELAY_VALIDATOR_FAILED")??;
    let listen = std::env::var("ZHIJIE_RELAY_LISTEN").unwrap_or_else(|_| "127.0.0.1:40000".into());
    let certificate = std::fs::read(
        std::env::var("ZHIJIE_RELAY_CERT_DER").map_err(|_| "ZHIJIE_RELAY_CERT_DER is required")?,
    )
    .map_err(|_| "RELAY_CERT_READ_FAILED")?;
    let certificates = certificate_chain(
        certificate,
        std::env::var_os("ZHIJIE_RELAY_INTERMEDIATES_DER").as_deref(),
    )?;
    let key = std::fs::read(
        std::env::var("ZHIJIE_RELAY_KEY_DER").map_err(|_| "ZHIJIE_RELAY_KEY_DER is required")?,
    )
    .map_err(|_| "RELAY_KEY_READ_FAILED")?;
    let relay = QuicRelayServer::bind(
        listen.parse().map_err(|_| "RELAY_LISTEN_INVALID")?,
        certificates,
        rustls::pki_types::PrivatePkcs8KeyDer::from(key).into(),
        Arc::new(validator),
    )?;
    let management = if let Some(key) = revocation_key {
        let address = std::env::var("ZHIJIE_RELAY_MANAGEMENT_LISTEN")
            .unwrap_or_else(|_| "127.0.0.1:40001".into());
        Some(
            RelayManagementServer::bind(
                address
                    .parse()
                    .map_err(|_| "RELAY_MANAGEMENT_LISTEN_INVALID")?,
                key,
                relay.revocations(),
            )
            .await?,
        )
    } else {
        None
    };
    println!("Relay listening on {}", relay.local_addr());
    std::future::pending::<()>().await;
    if let Some(management) = management {
        management.stop().await;
    }
    relay.stop().await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn absent_intermediates_preserve_the_single_certificate() {
        let chain = certificate_chain(vec![1], None).unwrap();
        assert_eq!(chain, [CertificateDer::from(vec![1])]);
    }

    #[test]
    fn empty_paths_are_not_silently_skipped() {
        let paths = std::env::join_paths(["", "issuer.der"]).unwrap();
        for value in [OsStr::new(""), paths.as_os_str()] {
            assert_eq!(
                certificate_chain(vec![1], Some(value)).unwrap_err(),
                "RELAY_INTERMEDIATE_PATH_EMPTY"
            );
        }
    }

    #[test]
    fn intermediates_follow_configured_order_and_must_all_be_readable() {
        let dir = std::env::temp_dir().join(format!("zhijie-relay-chain-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let issuer = dir.join("direct issuer.der");
        let parent = dir.join("ancestor.der");
        let paths = std::env::join_paths([&issuer, &parent]).unwrap();
        let load = || certificate_chain(vec![1], Some(&paths));
        std::fs::write(&issuer, [2]).unwrap();
        assert_eq!(load().unwrap_err(), "RELAY_INTERMEDIATE_READ_FAILED");
        std::fs::write(&parent, []).unwrap();
        assert_eq!(load().unwrap_err(), "RELAY_INTERMEDIATE_CERT_EMPTY");
        std::fs::write(&parent, [3]).unwrap();
        let chain = load().unwrap();
        assert_eq!(chain, [1, 2, 3].map(|n| CertificateDer::from(vec![n])));
        std::fs::remove_file(issuer).unwrap();
        std::fs::remove_file(parent).unwrap();
        std::fs::remove_dir(dir).unwrap();
    }
}

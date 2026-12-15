use std::net::{SocketAddr, SocketAddrV4};

// 只嵌入公开的连接地址和证书名称。未打包的开发构建仍由运行环境配置。
pub(crate) fn endpoint() -> Result<Option<(SocketAddr, &'static str)>, &'static str> {
    parse(
        option_env!("ZHIJIE_PACKAGED_RELAY_ADDRESS"),
        option_env!("ZHIJIE_PACKAGED_RELAY_SERVER_NAME"),
    )
}

fn parse<'a>(
    address: Option<&str>,
    name: Option<&'a str>,
) -> Result<Option<(SocketAddr, &'a str)>, &'static str> {
    let (address, name) = match (address, name) {
        (None, None) => return Ok(None),
        (Some(address), Some(name)) => (address, name),
        _ => return Err("RELAY_TLS_CONFIGURATION_INVALID"),
    };

    // QUIC 客户端绑定 IPv4。允许测试网段，但拒绝本机、组播和非规范的目的地址。
    let socket: SocketAddrV4 = address.parse().map_err(|_| "RELAY_ADDRESS_INVALID")?;
    let ip = socket.ip();
    if socket.port() == 0
        || socket.to_string() != address
        || ip.is_loopback()
        || ip.is_link_local()
        || !(1..224).contains(&ip.octets()[0])
    {
        return Err("RELAY_ADDRESS_INVALID");
    }

    let valid_label = |label: &str| {
        (1..=63).contains(&label.len())
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    };
    if name.len() > 253
        || !name.split('.').all(valid_label)
        || !name
            .rsplit_once('.')
            .is_some_and(|(_, tld)| tld.bytes().any(|b| b.is_ascii_lowercase()))
    {
        return Err("RELAY_TLS_CONFIGURATION_INVALID");
    }
    Ok(Some((SocketAddr::V4(socket), name)))
}

#[cfg(test)]
mod tests {
    use super::*;

    const ADDRESS: &str = "10.0.1.2:40000";
    const NAME: &str = "relay-2.example.test";

    #[test]
    fn compiled_pair_matches_the_build_inputs() {
        let configured = endpoint().expect("invalid packaged relay");
        assert_eq!(
            configured.map(|(address, name)| (address.to_string(), name)),
            option_env!("ZHIJIE_PACKAGED_RELAY_ADDRESS")
                .map(str::to_owned)
                .zip(option_env!("ZHIJIE_PACKAGED_RELAY_SERVER_NAME"))
        );
    }

    #[test]
    fn only_an_absent_pair_allows_development_settings() {
        assert_eq!(parse(None, None), Ok(None));
        assert!(parse(Some(ADDRESS), None).is_err());
        assert!(parse(None, Some(NAME)).is_err());
        assert!(parse(Some(""), Some("")).is_err());
        assert_eq!(
            parse(Some(ADDRESS), Some(NAME)),
            Ok(Some((ADDRESS.parse().unwrap(), NAME)))
        );
    }

    #[test]
    fn rejects_noncanonical_or_unusable_ipv4_endpoints() {
        for address in [
            "localhost:40000",
            "10.0.1.2",
            "10.0.1.2:0",
            "10.0.1.2:080",
            "10.0.1.2:65536",
            "[::1]:443",
            "0.1.2.3:443",
            "127.0.0.2:443",
            "169.254.2.3:443",
            "224.0.0.1:443",
            "255.255.255.255:443",
        ] {
            assert_eq!(
                parse(Some(address), Some(NAME)),
                Err("RELAY_ADDRESS_INVALID"),
                "{address}"
            );
        }
    }

    #[test]
    fn requires_a_canonical_dns_name_for_tls() {
        for name in [
            "",
            "relay",
            "relay.123",
            "127.0.0.1",
            "relay.example.",
            "Relay.example",
            "relay..example",
            "relay-.example",
            "-relay.example",
            "relay_name.example",
            "relay.example:443",
            "https://relay.example",
            &format!("{}.example", "a".repeat(64)),
            &format!("{}a", "abc.".repeat(64)),
        ] {
            assert_eq!(
                parse(Some(ADDRESS), Some(name)),
                Err("RELAY_TLS_CONFIGURATION_INVALID"),
                "{name}"
            );
        }
    }
}

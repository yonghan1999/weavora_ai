//! 原生音频机制探针，不申请麦克风；两个终端在本进程，中间成员在独立进程。
mod transport;
use opus::{Application, Channels, Decoder, Encoder};
use sframe::{
    frame::{
        validation::{ReplayAttackProtectionStore, Tolerance},
        EncryptedFrameView, MediaFrameView, MonotonicCounter,
    },
    key::{DecryptionKey, EncryptionKey},
    CipherSuite,
};
use transport::{Peer, Result};

const SUITE: CipherSuite = CipherSuite::AesGcm256Sha512;
const RATE: u32 = 48000;
const SAMPLES: usize = 960;
const FRAMES: usize = 25;

fn secret() -> Result<[u8; 32]> {
    let mut bytes = [0; 32];
    getrandom::fill(&mut bytes).map_err(|e| e.to_string())?;
    Ok(bytes)
}

async fn probe(hz: u32, src: &Peer, dst: &mut Peer) -> Result<()> {
    let mut encoder = Encoder::new(RATE, Channels::Mono, Application::Voip)?;
    let mut decoder = Decoder::new(RATE, Channels::Mono)?;
    let previous = secret()?;
    let mut decoded = Vec::new();
    let mut window = ReplayAttackProtectionStore::new(Tolerance::new(32));
    let mut retired = previous;
    for (epoch, material) in [previous, secret()?].iter().enumerate() {
        let kid = epoch as u64 + 1;
        let send = EncryptionKey::derive_from(SUITE, kid, material)?;
        let receive = DecryptionKey::derive_from(SUITE, kid, material)?;
        // 使用新 ID 搭配旧秘密，确保失败不是因为 ID 不匹配。
        let wrong = DecryptionKey::derive_from(SUITE, kid, &retired)?;
        let mut counter = MonotonicCounter::default();
        for n in 0..FRAMES {
            let mut pcm = [0i16; SAMPLES];
            for (j, v) in pcm.iter_mut().enumerate() {
                let t = ((epoch * FRAMES + n) * SAMPLES + j) as f64 / f64::from(RATE);
                *v = (10000.0 * (std::f64::consts::TAU * f64::from(hz) * t).sin()) as i16;
            }
            let mut encoded = [0; 1275];
            let len = encoder.encode(&pcm, &mut encoded)?;
            let sealed = MediaFrameView::try_new(&mut counter, &encoded[..len])?.encrypt(&send)?;
            let wire: &[u8] = sealed.as_ref();
            src.send(((epoch * FRAMES + n) as u16) + 1, wire).await?;
            let returned = dst.receive().await?;
            if returned.as_slice() != wire {
                return Err("转发内容变化".into());
            }
            let frame = EncryptedFrameView::try_new(&returned)?;
            if epoch != 0 && frame.decrypt(&wrong).is_ok() {
                return Err("旧密钥可解密新音频".into());
            }
            let mut buf = Vec::new();
            let opened = frame.validated_decrypt_into(&receive, &mut buf, &mut window)?;
            if opened.payload() != &encoded[..len] {
                return Err("解密后编码帧不一致".into());
            }
            let count = decoder.decode(opened.payload(), &mut pcm, false)?;
            if count != SAMPLES {
                return Err("解码帧时长不符".into());
            }
            decoded.extend_from_slice(&pcm);
            if frame
                .validated_decrypt_into(&receive, &mut buf, &mut window)
                .is_ok()
            {
                return Err("接受了重放帧".into());
            }
        }
        retired = *material;
    }
    // 跳过编码启动的首帧；检验相干音调能量占比，不只计数或检查非零 PCM。
    let data = &decoded[SAMPLES..];
    let (mut x, mut y, mut e) = (0.0, 0.0, 0.0);
    for (i, &sample) in data.iter().enumerate() {
        let phase = std::f64::consts::TAU * f64::from(hz) * i as f64 / f64::from(RATE);
        let v = f64::from(sample);
        x += v * phase.cos();
        y += v * phase.sin();
        e += v * v;
    }
    let purity = 2.0 * (x * x + y * y) / (data.len() as f64 * e);
    if !purity.is_finite() || purity < 0.80 {
        return Err(format!("解码音调能量不足: {purity}").into());
    }
    println!("tone_hz={hz} decoded_frames={} tone_energy_ratio={purity:.3} retired_key_rejected={FRAMES} duplicates_rejected={}",FRAMES*2,FRAMES*2);
    Ok(())
}

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<()> {
    use std::{process::Stdio, time::Duration};
    use tokio::{process::Command, time::timeout};
    if std::env::args().nth(1).as_deref() == Some("forward") {
        return timeout(Duration::from_secs(45), transport::forward()).await?;
    }
    let mut child = Command::new(std::env::current_exe()?)
        .arg("forward")
        .kill_on_drop(true)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut tx = child.stdin.take().ok_or("missing signaling input")?;
    let mut rx = child.stdout.take().ok_or("missing signaling output")?;
    timeout(Duration::from_secs(40),async {
        let mut a=Peer::new().await?; let mut b=Peer::new().await?;
        for p in [&a,&b] {p.offer(&mut tx,&mut rx).await?;}
        for p in [&a,&b] {p.ready().await?;}
        probe(440,&a,&mut b).await?; probe(880,&b,&mut a).await?;
        drop(tx);
        if !child.wait().await?.success(){return Err("成员转发进程异常退出".into());}
        a.pc.close().await?;b.pc.close().await?;
        println!("transport=native-webrtc selected=loopback-host/host links=2 direction=both cloud_media=none");
        Ok(())
    }).await?
}

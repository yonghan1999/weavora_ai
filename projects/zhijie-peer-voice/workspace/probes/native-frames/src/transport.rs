use std::{error::Error, sync::Arc, time::Duration};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    sync::mpsc,
    time::sleep,
};
use webrtc::{
    api::{
        media_engine::{MediaEngine, MIME_TYPE_OPUS},
        setting_engine::SettingEngine,
        APIBuilder,
    },
    ice::network_type::NetworkType,
    ice_transport::ice_candidate_type::RTCIceCandidateType,
    peer_connection::{
        configuration::RTCConfiguration, peer_connection_state::RTCPeerConnectionState,
        sdp::session_description::RTCSessionDescription, RTCPeerConnection,
    },
    rtp::{header::Header, packet::Packet},
    rtp_transceiver::{rtp_codec::RTCRtpCodecCapability, rtp_sender::RTCRtpSender},
    track::track_local::{track_local_static_rtp::TrackLocalStaticRTP, TrackLocalWriter},
};

pub type Result<T> = std::result::Result<T, Box<dyn Error + Send + Sync>>;
pub struct Peer {
    pub pc: RTCPeerConnection,
    track: Arc<TrackLocalStaticRTP>,
    sender: Arc<RTCRtpSender>,
    packets: mpsc::Receiver<Packet>,
}

// 管道只交换 SDP，不传媒体或密钥；只收有界描述，不输出地址。
async fn write_desc(w: &mut (impl AsyncWrite + Unpin), desc: &RTCSessionDescription) -> Result<()> {
    let data = serde_json::to_vec(desc)?;
    w.write_u16(u16::try_from(data.len())?).await?;
    w.write_all(&data).await?;
    w.flush().await?;
    Ok(())
}
async fn read_desc(r: &mut (impl AsyncRead + Unpin)) -> Result<RTCSessionDescription> {
    let n = usize::from(r.read_u16().await?);
    let mut data = vec![0; n];
    r.read_exact(&mut data).await?;
    Ok(serde_json::from_slice(&data)?)
}
impl Peer {
    pub async fn new() -> Result<Self> {
        let mut media = MediaEngine::default();
        media.register_default_codecs()?;
        let mut settings = SettingEngine::default();
        settings.set_network_types(vec![NetworkType::Udp4]);
        settings.set_include_loopback_candidate(true);
        settings.set_ip_filter(Box::new(|ip| ip.is_loopback()));
        let api = APIBuilder::new()
            .with_media_engine(media)
            .with_setting_engine(settings)
            .build();
        let pc = api.new_peer_connection(RTCConfiguration::default()).await?;
        let track = Arc::new(TrackLocalStaticRTP::new(
            RTCRtpCodecCapability {
                mime_type: MIME_TYPE_OPUS.into(),
                clock_rate: 48000,
                channels: 2,
                ..Default::default()
            },
            "audio".into(),
            "room".into(),
        ));
        let sender = pc.add_track(track.clone()).await?;
        let (tx, packets) = mpsc::channel(8);
        pc.on_track(Box::new(move |remote, _, _| {
            let tx = tx.clone();
            Box::pin(async move {
                if !remote
                    .codec()
                    .capability
                    .mime_type
                    .eq_ignore_ascii_case(MIME_TYPE_OPUS)
                {
                    return;
                }
                while let Ok((pkt, _)) = remote.read_rtp().await {
                    if tx.send(pkt).await.is_err() {
                        break;
                    }
                }
            })
        }));
        Ok(Self {
            pc,
            track,
            sender,
            packets,
        })
    }
    async fn local(&self, desc: RTCSessionDescription) -> Result<RTCSessionDescription> {
        let mut done = self.pc.gathering_complete_promise().await;
        self.pc.set_local_description(desc).await?;
        done.recv().await;
        self.pc
            .local_description()
            .await
            .ok_or_else(|| "missing local SDP".into())
    }
    pub async fn offer(
        &self,
        w: &mut (impl AsyncWrite + Unpin),
        r: &mut (impl AsyncRead + Unpin),
    ) -> Result<()> {
        write_desc(w, &self.local(self.pc.create_offer(None).await?).await?).await?;
        self.pc.set_remote_description(read_desc(r).await?).await?;
        Ok(())
    }
    async fn answer(
        &self,
        r: &mut (impl AsyncRead + Unpin),
        w: &mut (impl AsyncWrite + Unpin),
    ) -> Result<()> {
        self.pc.set_remote_description(read_desc(r).await?).await?;
        write_desc(w, &self.local(self.pc.create_answer(None).await?).await?).await
    }
    pub async fn ready(&self) -> Result<()> {
        loop {
            match self.pc.connection_state() {
                RTCPeerConnectionState::Connected => break,
                RTCPeerConnectionState::Failed | RTCPeerConnectionState::Closed => {
                    return Err("ICE/DTLS failed".into())
                }
                _ => sleep(Duration::from_millis(20)).await,
            }
        }
        let pair = self
            .sender
            .transport()
            .ice_transport()
            .get_selected_candidate_pair()
            .await
            .ok_or("missing selected ICE pair")?;
        for c in [pair.local, pair.remote] {
            if c.typ != RTCIceCandidateType::Host
                || !c.address.parse::<std::net::IpAddr>()?.is_loopback()
            {
                return Err("not a loopback host candidate".into());
            }
        }
        Ok(())
    }
    pub async fn send(&self, seq: u16, bytes: &[u8]) -> Result<()> {
        let pkt = Packet {
            header: Header {
                version: 2,
                sequence_number: seq,
                timestamp: u32::from(seq) * 960,
                ..Default::default()
            },
            payload: bytes.to_vec().into(),
        };
        self.track.write_rtp(&pkt).await?;
        Ok(())
    }
    pub async fn receive(&mut self) -> Result<Vec<u8>> {
        Ok(self
            .packets
            .recv()
            .await
            .ok_or("closed track")?
            .payload
            .to_vec())
    }
}

// 中间成员只读取 RTP 并向另一个已建链成员复制密文，不导入编解码器或帧密钥。
pub async fn forward() -> Result<()> {
    let mut a = Peer::new().await?;
    let mut b = Peer::new().await?;
    let mut r = tokio::io::stdin();
    let mut w = tokio::io::stdout();
    for p in [&a, &b] {
        p.answer(&mut r, &mut w).await?;
    }
    for p in [&a, &b] {
        p.ready().await?;
    }
    let mut end = [0];
    loop {
        tokio::select! {
            p=a.packets.recv()=>{b.track.write_rtp(&p.ok_or("closed first track")?).await?;},
            p=b.packets.recv()=>{a.track.write_rtp(&p.ok_or("closed second track")?).await?;},
            n=r.read(&mut end)=>{if n?!=0{return Err("unexpected extra signaling".into());}break;},
        }
    }
    a.pc.close().await?;
    b.pc.close().await?;
    Ok(())
}

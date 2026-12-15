import app.weavora.zhijie.controlplane.ControlPlaneApplication;
import app.weavora.zhijie.controlplane.group.GroupService;
import app.weavora.zhijie.controlplane.identity.*;
import app.weavora.zhijie.controlplane.persistence.DatabaseMigration;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.nio.file.*;
import java.security.SecureRandom;
import java.sql.*;
import java.time.*;
import java.util.*;
import java.util.regex.Pattern;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.*;
import org.springframework.core.Ordered;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Isolated, time-limited text chat fixture. Never uses the organizer's other databases. */
@Configuration(proxyBeanMethods=false)
public class ChatTrial {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final String PROBE = UUID.randomUUID().toString();
    private static final Pattern READ = Pattern.compile(
        "/api/v1/(groups|friends|sync/cursor|groups/[0-9a-f-]{36}/(members|rooms|messages))");
    private static final Pattern WRITE = Pattern.compile(
        "/api/v1/(auth/(login|refresh|logout)|presence/heartbeat|groups/[0-9a-f-]{36}/messages)");

    private static String randomHex(int count) {
        byte[] bytes = new byte[count];
        RANDOM.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    @Bean
    FilterRegistrationBean<Filter> trialOnly() {
        Filter gate = new HttpFilter() {
            private long minute;
            private int attempts, total;
            private synchronized boolean withinLimit(boolean login) {
                long now = System.nanoTime()/60_000_000_000L;
                if (now != minute) { minute = now; attempts = 0; total = 0; }
                return ++total <= 1200 && (!login || ++attempts <= 24);
            }
            @Override protected void doFilter(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
                    throws IOException, ServletException {
                String path = req.getRequestURI();
                String query = req.getQueryString();
                boolean get = "GET".equals(req.getMethod());
                res.setHeader("Cache-Control","no-store");
                if (get && path.equals("/trial-ready") && query == null) {
                    res.setContentType("text/plain");
                    res.getWriter().write(PROBE);
                    return;
                }
                boolean ws = get && path.equals("/api/v1/ws") && query != null &&
                    query.matches("cursor=[0-9]{1,19}") && "websocket".equalsIgnoreCase(req.getHeader("Upgrade")) &&
                    req.getHeader("Authorization") != null;
                boolean read = get && READ.matcher(path).matches() &&
                    (query == null || (path.endsWith("/messages") && query.length() <= 256));
                boolean write = "POST".equals(req.getMethod()) && WRITE.matcher(path).matches() && query == null;
                if (!(ws || read || write)) { res.setStatus(404); return; }
                if (write && (req.getContentLengthLong() < 0 || req.getContentLengthLong() > 32768)) {
                    res.setStatus(413); return;
                }
                if (!withinLimit(path.equals("/api/v1/auth/login"))) { res.setStatus(429); return; }
                chain.doFilter(req, res);
            }
        };
        var registration = new FilterRegistrationBean<>(gate);
        registration.setOrder(Ordered.HIGHEST_PRECEDENCE);
        registration.addUrlPatterns("/*");
        return registration;
    }

    private static void initializeDatabase(Path data, String url, String appPassword) throws Exception {
        String migratePassword = randomHex(32);
        try (var admin = DriverManager.getConnection(url, "postgres", ""); var sql = admin.createStatement()) {
            sql.execute(Files.readString(Path.of("ops/database/bootstrap-roles.sql")));
            sql.execute("SET password_encryption='scram-sha-256'");
            sql.execute("ALTER ROLE zhijie_migrator LOGIN PASSWORD '" + migratePassword + "'");
            sql.execute("ALTER ROLE zhijie_app LOGIN PASSWORD '" + appPassword + "'");
            DatabaseMigration.run(Map.of("ZHIJIE_MIGRATION_DATABASE_URL", url,
                "ZHIJIE_MIGRATION_DATABASE_PASSWORD", migratePassword));
            try (var migration = DriverManager.getConnection(url, "zhijie_migrator", migratePassword);
                 var grant = migration.createStatement()) {
                grant.execute(Files.readString(Path.of("ops/database/grant-runtime.sql")));
            }
            sql.execute("ALTER ROLE zhijie_migrator NOLOGIN");
            // The new single-use cluster will only accept the low-privilege application role.
            Files.writeString(data.resolve("pg_hba.conf"), "host postgres zhijie_app 127.0.0.1/32 scram-sha-256\n",
                StandardOpenOption.TRUNCATE_EXISTING);
            sql.execute("SELECT pg_reload_conf()");
            for (int i=0; i<50; i++) {
                Thread.sleep(100);
                try (var check = DriverManager.getConnection(url, "postgres", "")) {
                    // Wait for PostgreSQL to reload the access policy.
                } catch (SQLException rejected) {
                    if ("28000".equals(rejected.getSQLState())) return;
                    throw rejected;
                }
            }
            throw new IllegalStateException("Database access policy not active");
        }
    }

    private static List<Map<String,String>> seed(ConfigurableApplicationContext context) {
        var accounts = context.getBean(IdentityRepository.class);
        var hash = context.getBean(CredentialProtector.class);
        var groups = context.getBean(GroupService.class);
        return new TransactionTemplate(context.getBean(PlatformTransactionManager.class)).execute(tx -> {
            var users = new ArrayList<Map<String,String>>();
            for (String group : List.of("A", "B")) {
                var ids = new ArrayList<String>();
                for (int i=1; i<=2; i++) {
                    String email = group.toLowerCase(Locale.ROOT) + i + "-" + randomHex(5) + "@example.test";
                    String password = randomHex(12);
                    String id = UUID.randomUUID().toString();
                    accounts.insertUser(new UserAccount(id,email,AccountStatus.ACTIVE,hash.hashPassword(password),Instant.now()));
                    ids.add(id);
                    users.add(Map.of("group",group,"email",email,"password",password));
                }
                var created = groups.createGroup(ids.getFirst(), "织界试聊 " + group, null, "本轮临时文字聊天");
                var invitation = groups.invite(ids.getFirst(), created.id(), ids.getLast());
                groups.acceptInvitation(ids.getLast(), invitation.id());
            }
            return users;
        });
    }

    public static void main(String[] args) throws Exception {
        Path dir = Path.of(args[0]).toRealPath();
        Path data = Files.createDirectory(dir.resolve("database"));
        var owner = ProcessHandle.of(Long.parseLong(args[1])).orElseThrow();
        try (var db = EmbeddedPostgres.builder().setDataDirectory(data)
                .setServerConfig("listen_addresses","127.0.0.1")
                .setServerConfig("log_statement","none").setCleanDataDirectory(true).start()) {
            String url = "jdbc:postgresql://127.0.0.1:" + db.getPort() + "/postgres";
            String password = randomHex(32);
            initializeDatabase(data, url, password);
            try (var ctx = new SpringApplication(ControlPlaneApplication.class,ChatTrial.class).run(
                    "--spring.profiles.active=runtime", "--server.address=127.0.0.1", "--server.port=18848",
                    "--spring.datasource.url="+url, "--spring.datasource.username=zhijie_app",
                    "--spring.datasource.password="+password, "--zhijie.mail.enabled=false", "--zhijie.voice.enabled=false",
                    "--zhijie.relay.revocation-enabled=false", "--server.forward-headers-strategy=none",
                    "--management.endpoints.enabled-by-default=false", "--server.tomcat.threads.max=16")) {
                Path credentials = dir.resolve("private.json");
                Files.writeString(credentials, new ObjectMapper().writeValueAsString(Map.of("users",seed(ctx))),
                    StandardOpenOption.CREATE_NEW);
                try {
                    Files.writeString(dir.resolve("ready.tmp"), PROBE, StandardOpenOption.CREATE_NEW);
                    Files.move(dir.resolve("ready.tmp"), dir.resolve("ready.txt"));
                    long deadline = System.nanoTime() + Duration.ofHours(2).toNanos();
                    while (owner.isAlive() && System.nanoTime() < deadline && !Files.exists(dir.resolve("stop"))) {
                        Thread.sleep(500);
                    }
                } finally { Files.deleteIfExists(credentials); }
            }
        }
    }
}

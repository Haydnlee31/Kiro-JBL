package app.kiro.android;

import static org.junit.Assert.*;

import org.junit.Test;

public class ServerOriginTest {
    @Test public void canonicalizesHostAndDefaultPortOnly() {
        ServerOrigin origin = ServerOrigin.parse("  HTTPS://Clinic.Example:443/  ", false);
        assertEquals("https://clinic.example", origin.address);
        assertTrue(origin.contains("https://CLINIC.example:443/api/v1/auth/me"));
        assertTrue(origin.contains("https://clinic.example/patient?return=%2F#home"));
        assertTrue(origin.contains("https://clinic.example/login?next=https://untrusted.test"));
        assertFalse(origin.contains("https://clinic.example:8443/"));
        assertFalse(origin.contains("http://clinic.example/"));
        assertFalse(origin.contains(null));
    }

    @Test public void honorsCustomPortsAndLiteralIpv4() {
        ServerOrigin origin = ServerOrigin.parse("https://192.168.1.10:3443", false);
        assertTrue(origin.contains("https://192.168.1.10:3443/"));
        assertFalse(origin.contains("https://192.168.1.10/"));
        assertFalse(origin.contains("https://192.168.1.10:3444/"));
    }

    @Test public void onlyDebugMayUseExactLocalhostHttp() {
        ServerOrigin local = ServerOrigin.parse("http://localhost:3000", true);
        assertTrue(local.contains("http://localhost:3000/api"));
        assertFalse(local.contains("http://localhost:8000/api"));
        assertNull(ServerOrigin.parse(local.address, false));
        for (String host : new String[]{"127.0.0.1", "localhost.evil", "test.localhost", "10.0.2.2", "[::1]"}) {
            assertNull(host, ServerOrigin.parse("http://" + host + ":3000", true));
        }
    }

    @Test public void rejectsPathsCredentialsAmbiguousAuthoritiesAndNonWebSchemes() {
        assertNull(ServerOrigin.parse(null, true));
        for (String value : new String[]{"", "clinic.example", "https://", "https://clinic.example/login",
                "https://clinic.example?token=secret", "https://clinic.example/#code", "https://a:b@clinic.example",
                "https://clinic.example:", "https://clinic.example:0", "https://clinic.example:65536",
                "https://clinic.example:0443", "https://clinic.example.", "https://.clinic", "https://a..b",
                "https://-clinic.example", "https://clinic.example%2f@evil", "https://127.1", "https://0177.0.0.1",
                "https://256.1.1.1", "https://0x7f000001", "https://2130706433", "https://clinic.example\\@evil",
                "https://clinic.example\n.evil", "javascript:alert(1)", "file:///secret", "content://clinic.example"}) {
            assertNull(value, ServerOrigin.parse(value, true));
        }
    }

    @Test public void rejectsCrossOriginNavigationAndSpoofedPermissionOrigins() {
        ServerOrigin origin = ServerOrigin.parse("https://clinic.example", true);
        for (String url : new String[]{"https://clinic.example.evil/", "https://clinic.example@evil/",
                "https://evil@clinic.example/", "https://a.clinic.example/", "https://clinic.example%00.evil/",
                "https://clinic.example\\evil", "https://clinic.example:443.evil/", "https://clinic.example\n.evil",
                "//clinic.example/path", "intent://clinic.example", "data:text/html,test", "about:blank",
                "blob:https://clinic.example/object", "file:///android_asset/index.html", "javascript:void(0)"}) {
            assertFalse(url, origin.contains(url));
        }
    }
}

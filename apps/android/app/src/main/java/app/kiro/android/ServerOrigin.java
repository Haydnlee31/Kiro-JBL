package app.kiro.android;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class ServerOrigin {
    private static final Pattern ADDRESS = Pattern.compile(
            "(https?)://([a-z0-9.-]{1,253})(?::([1-9][0-9]{0,4}))?([/?#][^\\p{Cntrl}\\\\]*)?",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DNS_LABEL = Pattern.compile("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?");
    private static final Pattern IPV4_PART = Pattern.compile("0|[1-9][0-9]{0,2}");

    final String address;
    final String host;

    private ServerOrigin(String address, String host) {
        this.address = address;
        this.host = host;
    }

    static ServerOrigin parse(String input, boolean debug) {
        if (input == null) return null;
        Matcher match = ADDRESS.matcher(input.trim());
        if (!match.matches() || (match.group(4) != null && !"/".equals(match.group(4)))) return null;

        String host = match.group(2).toLowerCase(Locale.ROOT);
        if (!validHost(host)) return null;
        String address = canonicalAddress(match);
        if (address == null) return null;
        if (address.startsWith("http:") && !(debug && host.equals("localhost"))) return null;
        return new ServerOrigin(address, host);
    }

    boolean contains(String url) {
        if (url == null) return false;
        Matcher match = ADDRESS.matcher(url);
        return match.matches() && address.equals(canonicalAddress(match));
    }

    private static String canonicalAddress(Matcher match) {
        String scheme = match.group(1).toLowerCase(Locale.ROOT);
        String authority = scheme + "://" + match.group(2).toLowerCase(Locale.ROOT);
        if (match.group(3) == null) return authority;
        int port = Integer.parseInt(match.group(3));
        if (port > 65535) return null;
        return port == (scheme.equals("https") ? 443 : 80) ? authority : authority + ":" + port;
    }

    private static boolean validHost(String host) {
        String[] labels = host.split("\\.", -1);
        for (String label : labels) {
            if (!DNS_LABEL.matcher(label).matches()) return false;
        }
        if (!labels[labels.length - 1].matches("[0-9]+|0x[0-9a-f]*")) return true;
        if (labels.length != 4) return false;
        for (String label : labels) {
            if (!IPV4_PART.matcher(label).matches() || Integer.parseInt(label) > 255) return false;
        }
        return true;
    }
}

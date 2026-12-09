// Test helper: a JWT with these claims (unsigned: the app never checks signatures, the API does).
export function fakeToken(claims) {
    const b64 = (obj) => btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(obj))))
        .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    return `${b64({ alg: 'RS256' })}.${b64(claims)}.signature`;
}

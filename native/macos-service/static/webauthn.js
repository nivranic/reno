(function () {
  'use strict';

  function b64urlToBuf(value) {
    if (!value) return new Uint8Array(0);
    var s = String(value).replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    var raw = atob(s);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  function bufToB64url(buf) {
    if (!buf) return '';
    var bytes = new Uint8Array(buf);
    var s = '';
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function prepareCreationOptions(options) {
    var copy = JSON.parse(JSON.stringify(options));
    copy.challenge = b64urlToBuf(copy.challenge);
    if (copy.user) copy.user.id = b64urlToBuf(copy.user.id);
    if (copy.excludeCredentials) {
      copy.excludeCredentials = copy.excludeCredentials.map(function (item) {
        return Object.assign({}, item, { id: b64urlToBuf(item.id) });
      });
    }
    return copy;
  }

  function prepareRequestOptions(options) {
    var copy = JSON.parse(JSON.stringify(options));
    copy.challenge = b64urlToBuf(copy.challenge);
    if (copy.allowCredentials) {
      copy.allowCredentials = copy.allowCredentials.map(function (item) {
        return Object.assign({}, item, { id: b64urlToBuf(item.id) });
      });
    }
    return copy;
  }

  function serializeRegistration(credential) {
    var response = credential.response || {};
    return {
      id: credential.id,
      rawId: bufToB64url(credential.rawId),
      type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment || null,
      clientExtensionResults: credential.getClientExtensionResults
        ? credential.getClientExtensionResults()
        : {},
      response: {
        clientDataJSON: bufToB64url(response.clientDataJSON),
        attestationObject: bufToB64url(response.attestationObject),
        transports: response.getTransports ? response.getTransports() : []
      }
    };
  }

  function serializeAssertion(credential) {
    var response = credential.response || {};
    return {
      id: credential.id,
      rawId: bufToB64url(credential.rawId),
      type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment || null,
      clientExtensionResults: credential.getClientExtensionResults
        ? credential.getClientExtensionResults()
        : {},
      response: {
        clientDataJSON: bufToB64url(response.clientDataJSON),
        authenticatorData: bufToB64url(response.authenticatorData),
        signature: bufToB64url(response.signature),
        userHandle: response.userHandle ? bufToB64url(response.userHandle) : null
      }
    };
  }

  window.RemoteMacWebAuthn = {
    available: function () {
      return typeof window.PublicKeyCredential === 'function' &&
        !!navigator.credentials && !!navigator.credentials.create && !!navigator.credentials.get;
    },
    create: function (options) {
      return navigator.credentials.create({ publicKey: prepareCreationOptions(options) });
    },
    get: function (options) {
      return navigator.credentials.get({ publicKey: prepareRequestOptions(options) });
    },
    serializeRegistration: serializeRegistration,
    serializeAssertion: serializeAssertion
  };
})();

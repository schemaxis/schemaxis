// Copyright (C) 2026 David L. F. Gaden.
// HTTP errors carry structured faults. Every address is relative to the page,
// which is served under the token made for this launch.

export class ApiError extends Error {
  constructor(fault) {
    super(fault.message || fault.code || 'The server rejected the request.');
    this.code = fault.code || 'API_ERROR';
    this.fault = fault;
  }
}

export class Api {

  async request(path, body, {timeout = 30000, parse} = {}) {
    const controller = new AbortController();
    const timer = timeout === null ? null : setTimeout(() => controller.abort(), timeout);
    const headers = {};
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    try {
      const response = await fetch(path.replace(/^\//, ''), {
        method: body === undefined ? 'GET' : 'POST',
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: 'no-store',
        credentials: 'same-origin',
        referrerPolicy: 'no-referrer',
        signal: controller.signal,
      });
      let data;
      try {
        data = parse ? parse(await response.text()) : await response.json();
      } catch (error) {
        if (parse && !(error instanceof SyntaxError) && error.name !== 'AbortError') {
          throw new ApiError({code: 'INVALID_RESPONSE', message: error.message});
        }
        if (error.name === 'AbortError') throw error;
        throw new ApiError({code: 'INVALID_RESPONSE', message: `HTTP ${response.status}: expected JSON`});
      }
      if (data && data.fault) {
        throw new ApiError(data.fault);
      }
      if (!response.ok) {
        throw new ApiError({code: 'HTTP_ERROR', message: `HTTP ${response.status}`});
      }
      return data;
    } catch (error) {
      if (error.name === 'AbortError') {
        throw new ApiError({
          code: 'TIMEOUT',
          message: 'The server did not respond in time. The request may still complete; refresh before retrying.',
        });
      }
      if (error instanceof ApiError) {
        throw error;
      }
      throw new ApiError({code: 'NETWORK_ERROR', message: 'The Studio server is not reachable. Is it still running?'});
    } finally {
      clearTimeout(timer);
    }
  }

  get(path, params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      if (value !== undefined && value !== null) {
        query.set(key, value);
      }
    }
    return this.request(path + (query.size ? `?${query}` : ''));
  }

  post(path, body, options) {
    return this.request(path, body || {}, options);
  }
}

export const api = new Api();

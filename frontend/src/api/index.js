import axios from 'axios'
import { resolveApiBaseUrl } from './baseUrl'

// Create axios instance
const service = axios.create({
  baseURL: resolveApiBaseUrl(import.meta.env),
  xsrfCookieName: 'crowdlens_csrf',
  xsrfHeaderName: 'X-CrowdLens-CSRF',
  timeout: 300000, // 5 minute timeout (ontology generation may require longer time)
  headers: {
    'Content-Type': 'application/json'
  }
})

if (import.meta.env && import.meta.env.VITE_DEMO_MODE === 'true') {
  service.defaults.adapter = async config => {
    const { handleDemoRequest } = await import('../demo/demoApiAdapter')
    return handleDemoRequest(config)
  }
}

// Request interceptor
service.interceptors.request.use(
  config => {
    return config
  },
  error => {
    console.error('Request error:', error)
    return Promise.reject(error)
  }
)

// Response interceptor (fault-tolerant retry mechanism)
service.interceptors.response.use(
  response => {
    const res = response.data

    // If the returned status code is not success, throw error
    if (!res.success && res.success !== undefined) {
      console.error('API Error:', res.error || res.message || 'Unknown error')
      return Promise.reject(new Error(res.error || res.message || 'Error'))
    }

    return res
  },
  error => {
    console.error('Response error:', error)

    // Handle timeout
    if (error.code === 'ECONNABORTED' && error.message.includes('timeout')) {
      console.error('Request timeout')
    }

    // Handle network error
    if (error.message === 'Network Error') {
      console.error('Network error - please check your connection')
    }

    const detail = error.response?.data?.error || error.response?.data?.message
    if (typeof detail === 'string' && detail.trim()) error.message = detail
    return Promise.reject(error)
  }
)

// Request function with retry
export const requestWithRetry = async (requestFn, maxRetries = 3, delay = 1000) => {
  for (let i = 0; i < maxRetries; i++) {
    try {
      return await requestFn()
    } catch (error) {
      // A refused request (4xx) fails the same way each time; only 408 and 429 can change.
      const status = error.response?.status
      const refused = status >= 400 && status < 500 && status !== 408 && status !== 429
      if (i === maxRetries - 1 || refused) throw error

      console.warn(`Request failed, retrying (${i + 1}/${maxRetries})...`)
      await new Promise(resolve => setTimeout(resolve, delay * Math.pow(2, i)))
    }
  }
}

export default service

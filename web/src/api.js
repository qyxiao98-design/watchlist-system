export async function getJson(path) {
  const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store' })
  if (!response.ok) throw new Error(response.status === 401 ? '登录状态无效' : `读取失败 (${response.status})`)
  return response.json()
}

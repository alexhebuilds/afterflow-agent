import { defineStore } from 'pinia'
import type { CatalogManifest, Product, Resource } from './types'

const CATALOG_ROOT = '/catalog'
let bootPromise: Promise<void> | null = null
let resourcesPromise: Promise<void> | null = null
const shardPromises = new Map<string, Promise<Record<string, string>>>()

async function fetchJson<T>(path: string): Promise<T> {
  const response = await fetch(`${CATALOG_ROOT}/${path}`)
  if (!response.ok) {
    throw new Error(`Catalog request failed: ${response.status} ${path}`)
  }
  return response.json() as Promise<T>
}

export const useCatalogStore = defineStore('prototype-catalog', {
  state: () => ({
    manifest: null as CatalogManifest | null,
    products: [] as Product[],
    resources: [] as Resource[],
    product_index: {} as Record<string, Product>,
    resource_index: {} as Record<string, Resource>,
    body_index: {} as Record<string, string>,
    loaded_shards: [] as string[],
    loading: false,
    resources_loading: false,
    error: '',
    resource_drawer_id: null as string | null,
    body_loading_id: null as string | null,
    body_error: '',
  }),
  getters: {
    ready: state => Boolean(state.manifest && state.products.length),
    resources_ready: state => Boolean(state.resources.length),
    productById: state => (productId: string) => state.product_index[productId],
    resourceById: state => (resourceId: string) => state.resource_index[resourceId],
    resourcesForProduct: state => (productId: string) => {
      const product = state.product_index[productId]
      if (!product) return []
      return product.resource_ids
        .map(resourceId => state.resource_index[resourceId])
        .filter((resource): resource is Resource => Boolean(resource))
    },
    activeResource: state => state.resource_drawer_id
      ? state.resource_index[state.resource_drawer_id]
      : undefined,
    activeResourceBody: state => state.resource_drawer_id
      ? state.body_index[state.resource_drawer_id] ?? ''
      : '',
  },
  actions: {
    async boot() {
      if (this.ready) return
      if (bootPromise) return bootPromise
      this.loading = true
      this.error = ''
      bootPromise = Promise.all([
        fetchJson<CatalogManifest>('manifest.json'),
        fetchJson<Product[]>('products.json'),
      ]).then(([manifest, products]) => {
        this.manifest = manifest
        this.products = products
        this.product_index = Object.fromEntries(
          products.map(product => [product.product_id, product]),
        )
      }).catch(error => {
        this.error = error instanceof Error ? error.message : '产品目录加载失败'
        throw error
      }).finally(() => {
        this.loading = false
        bootPromise = null
      })
      return bootPromise
    },
    async ensureResources() {
      if (this.resources_ready) return
      if (resourcesPromise) return resourcesPromise
      this.resources_loading = true
      this.error = ''
      resourcesPromise = fetchJson<Resource[]>('resources.json').then(resources => {
        this.resources = resources
        this.resource_index = Object.fromEntries(
          resources.map(resource => [resource.resource_id, resource]),
        )
      }).catch(error => {
        this.error = error instanceof Error ? error.message : '资料索引加载失败'
        throw error
      }).finally(() => {
        this.resources_loading = false
        resourcesPromise = null
      })
      return resourcesPromise
    },
    async loadResourceBody(resource: Resource) {
      if (!resource.body_available || !resource.body_shard || this.body_index[resource.resource_id]) return
      this.body_loading_id = resource.resource_id
      this.body_error = ''
      const shard = resource.body_shard
      let promise = shardPromises.get(shard)
      if (!promise) {
        promise = fetchJson<Record<string, string>>(`article-bodies/${shard}.json`)
        shardPromises.set(shard, promise)
      }
      try {
        const bodies = await promise
        Object.assign(this.body_index, bodies)
        if (!this.loaded_shards.includes(shard)) this.loaded_shards.push(shard)
      } catch (error) {
        shardPromises.delete(shard)
        this.body_error = error instanceof Error ? error.message : '资料正文加载失败'
      } finally {
        if (this.body_loading_id === resource.resource_id) this.body_loading_id = null
      }
    },
    async openResource(resourceId: string) {
      if (!resourceId) return
      await this.ensureResources()
      const resource = this.resourceById(resourceId)
      if (!resource) {
        this.error = `未找到资料 ${resourceId}`
        return
      }
      this.resource_drawer_id = resourceId
      await this.loadResourceBody(resource)
    },
    closeResource() {
      this.resource_drawer_id = null
      this.body_loading_id = null
      this.body_error = ''
    },
  },
})

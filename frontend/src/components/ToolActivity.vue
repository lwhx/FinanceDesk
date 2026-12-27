<script setup lang="ts">
import type {Usage} from '../accessCheck'
import {stamp} from '../time'
defineProps<{usage?:Usage}>()
</script>
<template>
  <div class="activity">
    <div v-if="usage?.handshake">最近握手 {{stamp(usage.handshake.time)}} · 客户端版本 {{usage.handshake.version||'未识别'}} · MCP 协议 {{usage.handshake.protocol||'未知'}} · 站点 {{usage.handshake.server}}</div>
    <div v-if="usage?.discovery">最近查询目录 · {{stamp(usage.discovery.time)}} · 返回 {{usage.discovery.count}} 个工具 · 权限上限 {{usage.discovery.expected??usage.discovery.count}}</div>
    <div v-if="usage?.discovery?.missing_tools?.length">缺少 {{usage.discovery.missing_tools.join('、')}}</div>
    <div v-if="usage?.discovery?.unexpected">重复或未识别 {{usage.discovery.unexpected}} 个，请重新核对授权和目录。</div>
    <div v-if="usage?.call">最近调用 · {{stamp(usage.call.time)}} · <code>{{usage.call.tool}}</code> · {{usage.call.preview?'预览 · ':''}}{{usage.call.ok?'成功':'失败'}} · 当次权限可用 {{usage.call.count}} 个工具</div>
    <div v-else>暂无工具调用记录</div>
    <div v-if="usage?.publication">最近投递请求 · {{stamp(usage.publication.time)}} · {{usage.publication.preview?'预检':'提交请求'}} · {{usage.publication.strict?'严格':'普通'}} · {{usage.publication.ok?'成功':'失败'}}
      <div v-if="usage.publication.missing?.length">可能使用旧版协议或省略了参数。本次未提供或不符合三时段规范的字段有 {{usage.publication.missing.join('、')}}。请刷新目录，对比客户端定义并先预检。</div>
      <div v-else-if="usage.publication.missing">本次包含全部预检参数及三时段标记。</div>
      <div v-else>未取得客户端参数清单，请对比工具定义。</div>
    </div>
  </div>
</template>
<style scoped>.activity{overflow-wrap:anywhere;margin:4px 0 10px;font-size:13px}</style>

<template>
  <md-toolbar class="md-dense fill-width">
    <span class="md-subheading">{{ count }} selected</span>
    <span style="flex: 1"></span>
    <md-button class="md-icon-button" @click="$emit('download')">
      <md-icon>cloud_download</md-icon>
      <md-tooltip md-direction="top">Download selected</md-tooltip>
    </md-button>
    <md-button class="md-icon-button" @click="$emit('clear')">
      <md-icon>clear</md-icon>
      <md-tooltip md-direction="top">Clear selection</md-tooltip>
    </md-button>
  </md-toolbar>
</template>

<script lang="ts">
import Vue from "vue";
import Component from "vue-class-component";
import { Prop } from "vue-property-decorator";

@Component
export default class FileSelectionToolbar extends Vue {
  @Prop({ type: Number, required: true })
  public count: number;
}
</script>

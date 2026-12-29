import { BaseApp } from "@zeppos/zml/base-app";

App(
  BaseApp({
    globalData: {
      lastResult: null,
    },
    onCreate() {
      // Entry lifecycle
    },
    onDestroy() {
      // Teardown lifecycle
    },
  })
);

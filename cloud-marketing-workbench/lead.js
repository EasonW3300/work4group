(function () {
  "use strict";

  var form = document.querySelector("[data-lead-form]");
  var mobileInput = document.querySelector("#mobile");
  var submitButton = document.querySelector("[data-lead-submit]");
  var contextText = document.querySelector("[data-lead-context]");
  var statusText = document.querySelector("[data-lead-status]");
  var phonePattern = /^1[3-9]\d{9}$/;
  var sourcePattern = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
  var params = new URLSearchParams(window.location.search);
  var context = readContext();

  function setStatus(message, state) {
    statusText.textContent = message;
    statusText.dataset.state = state || "";
  }

  function readSingle(name) {
    var values = params.getAll(name);
    return values.length === 1 ? values[0] : "";
  }

  function readContext() {
    var value = {
      qr: readSingle("qr"),
      product: readSingle("product"),
      platform: readSingle("platform"),
      source: readSingle("source")
    };
    var validQr = /^qr_[a-f0-9]{32}$/.test(value.qr);
    var validProduct = /^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/.test(value.product);
    var validPlatform = value.platform === "xiaohongshu" || value.platform === "wechat";
    if (!validQr || !validProduct || !validPlatform || !sourcePattern.test(value.source)) {
      return null;
    }
    return value;
  }

  function disableForm(message) {
    mobileInput.disabled = true;
    submitButton.disabled = true;
    contextText.textContent = "无法核验本次访问";
    setStatus(message, "error");
  }

  function enableForm(record) {
    contextText.textContent = record.product_name + " · " + record.platform_name;
    mobileInput.disabled = false;
    submitButton.disabled = false;
    mobileInput.focus();
    setStatus("", "");
  }

  function matchesContext(record) {
    return record &&
      record.id === context.qr &&
      record.product_id === context.product &&
      record.platform_id === context.platform &&
      record.source === context.source;
  }

  async function loadContext() {
    if (!context) {
      disableForm("二维码参数不完整或格式不正确，请重新扫码进入。");
      return;
    }
    try {
      var response = await fetch("/api/tracking/qrcodes/" + encodeURIComponent(context.qr), {
        headers: { "Accept": "application/json" }
      });
      if (!response.ok) {
        throw new Error("context unavailable");
      }
      var record = await response.json();
      if (!matchesContext(record)) {
        throw new Error("context mismatch");
      }
      enableForm(record);
    } catch (_error) {
      disableForm("二维码信息无效或已失效，请联系内容发布方。");
    }
  }

  mobileInput.addEventListener("input", function () {
    mobileInput.value = mobileInput.value.replace(/\D/g, "").slice(0, 11);
    mobileInput.setCustomValidity("");
    setStatus("", "");
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (!context || !phonePattern.test(mobileInput.value)) {
      mobileInput.setCustomValidity("请输入正确的 11 位手机号");
      mobileInput.reportValidity();
      setStatus("请输入正确的 11 位手机号。", "error");
      return;
    }

    submitButton.disabled = true;
    mobileInput.disabled = true;
    setStatus("正在提交…", "pending");
    try {
      var response = await fetch("/api/tracking/leads", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify({
          qr_id: context.qr,
          product_id: context.product,
          platform_id: context.platform,
          source: context.source,
          mobile: mobileInput.value
        })
      });
      var result = await response.json();
      if (!response.ok || !result.redirect_url) {
        throw new Error("submission failed");
      }
      setStatus("提交成功，即将前往产品官网。", "success");
      window.setTimeout(function () {
        window.location.assign(result.redirect_url);
      }, 800);
    } catch (_error) {
      mobileInput.disabled = false;
      submitButton.disabled = false;
      setStatus("提交失败，请稍后重试。", "error");
    }
  });

  loadContext();
}());

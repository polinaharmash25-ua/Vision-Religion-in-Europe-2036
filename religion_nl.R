# religion_nl.R — believing / belonging / practising, Нідерланди (EVS/WVS, ZA7505)
# Що робить: (1) таблиця за когортами і хвилями, (2) прогноз до 2036 з діапазоном, (3) самотест.
# Запуск у RStudio: вкажіть шлях до zip нижче -> Ctrl+Shift+Enter (Source).
#install.packages(c("haven", "dplyr", "ggplot2"))   # потрібен R >= 4.1

install.packages(c("haven", "dplyr", "ggplot2")) 
library(haven)
library(dplyr)
library(ggplot2)
file.choice() 
set.seed(1)

# ---- 0. Дані ---------------------------------------------------------------
sav <- unzip(zip_path, exdir = tempdir())[1]
d <- read_sav(sav, col_select = c(cntry, year, gwght, F025, F028, F034, X002)) |>
  zap_labels() |> filter(cntry == 528) |>                      # 528 = Нідерланди
  mutate(across(c(F025, F028, F034, X002), ~ ifelse(.x < 0, NA, .x)),   # від'ємні коди = пропуски
         w = gwght, year = as.integer(year), by = X002,
         belonging  = as.numeric(F025 > 0),    # належить до конфесії
         believing  = as.numeric(F034 == 1),   # вважає себе «релігійною людиною»
         practising = as.numeric(F028 <= 3),   # богослужіння >= 1 раз на місяць
         cohort = cut(by, c(0, 1945, 1960, 1975, 1990, 3000),
                      labels = c("≤1945", "1946–60", "1961–75", "1976–90", "1991+")))
dims <- c("believing", "belonging", "practising")

# ---- 1. Рівні за когортами і хвилями (%) -----------------------------------
pct <- function(x, w) 100 * weighted.mean(x, w, na.rm = TRUE)
tab <- bind_rows(lapply(dims, function(v) {
  by_coh <- d |> filter(!is.na(cohort)) |> group_by(year, cohort = as.character(cohort)) |>
    summarise(pct = pct(.data[[v]], w), n = sum(!is.na(.data[[v]])), .groups = "drop")
  all_ <- d |> group_by(year) |> summarise(cohort = "Усі", pct = pct(.data[[v]], w),
                                           n = sum(!is.na(.data[[v]])), .groups = "drop")
  bind_rows(by_coh, all_) |> mutate(dimension = v)
}))
tab <- tab |> mutate(cohort = factor(cohort, c("≤1945", "1946–60", "1961–75", "1976–90", "1991+", "Усі")),
                     dimension = factor(dimension, dims)) |> arrange(dimension, cohort, year)
print(as.data.frame(mutate(tab, pct = round(pct, 1))), row.names = FALSE)
print(ggplot(filter(tab, cohort != "Усі"), aes(cohort, pct, colour = factor(year), group = year)) +
        geom_line() + geom_point() + facet_wrap(~ dimension, scales = "free_y") +
        labs(x = "Когорта народження", y = "% дорослих", colour = "Рік") + theme_minimal())

# ---- 2. Прогноз: когортне заміщення + зсув усередині когорт -----------------
Bm <- 0.11; Am <- 0.010 * exp(-Bm * 65)                         # наближена смертність (Гомперц)
surv <- function(age, h) exp(-Am / Bm * (exp(Bm * (age + h)) - exp(Bm * age)))
mids <- c(1936, 1953, 1968, 1983)                               # середні роки народження когорт 1-4

project <- function(dat, v, target, lam = 0, mult = 0, flat = TRUE) {
  base <- max(dat$year); two <- n_distinct(dat$year) > 1       # остання хвиля навчання
  m <- dat |> filter(!is.na(.data[[v]]), !is.na(cohort)) |>
    mutate(y = .data[[v]], period = (year - base) / 5)
  fit <- glm(f, family = quasibinomial, data = m, weights = w)
  lv <- coef(fit)[1:5]                                          # логіт-рівень кожної когорти
  beta <- if (two) coef(fit)[["period"]] else 0                 # зсув за 5 років (одна хвиля -> 0)
  b <- dat |> filter(year == base, !is.na(cohort))
  bmax <- max(b$by, na.rm = TRUE); mid5 <- (1991 + bmax) / 2; md <- c(mids, mid5)
  h <- target - base
  size <- sapply(levels(b$cohort), function(k) sum(b$w[b$cohort == k])) * surv(base - md, h)
  per_year <- sum(b$w[b$by >= bmax - 12 & b$by <= bmax]) / 13  # вага однієї «нової» річної когорти
  n_new <- max(target - 18 - bmax, 0); new_mid <- (bmax + 1 + target - 18) / 2
  s <- min(coef(lm(lv[3:5] ~ md[3:5]))[[2]], 0)                 # когортний нахил (лише спадний)
  lv_new <- lv[5] + if (flat) 0 else mult * s * (new_mid - mid5)
  drift <- lam * min(beta, 0) * h / 5
  p <- plogis(c(lv, lv_new) + drift); pop <- c(size, per_year * n_new)
  sum(pop * p) / sum(pop)
}
# A стабілізація | B базовий (половина спаду) | C прискорена секуляризація (повний спад)
scen <- list(A = list(lam = 0, mult = 0, flat = TRUE),
             B = list(lam = 0.5, mult = 1, flat = FALSE),
             C = list(lam = 1, mult = 2, flat = FALSE))
run <- function(dat, v, target, B = 200) {
  est <- sapply(scen, function(s) project(dat, v, target, s$lam, s$mult, s$flat))
  sims <- replicate(B, {                                        # бутстреп усередині хвиль
    bs <- dat |> group_by(year) |> slice_sample(prop = 1, replace = TRUE) |> ungroup()
    sapply(scen, function(s) project(bs, v, target, s$lam, s$mult, s$flat))
  })
  data.frame(dimension = v, scenario = names(scen), estimate = 100 * est,
             lo = 100 * apply(sims, 1, quantile, 0.025), hi = 100 * apply(sims, 1, quantile, 0.975))
}
fc <- bind_rows(lapply(dims, function(v) run(d, v, 2036)))
rng <- fc |> group_by(dimension) |>                             # підсумковий діапазон = огинаюча A–C
  summarise(base_2036 = round(estimate[scenario == "B"], 1), range_lo = round(min(lo), 1), range_hi = round(max(hi), 1))
print(mutate(fc, across(c(estimate, lo, hi), ~ round(.x, 1))), row.names = FALSE)
print(as.data.frame(rng), row.names = FALSE)

obs <- filter(tab, cohort == "Усі")
print(ggplot() +
        geom_line(data = obs, aes(year, pct)) + geom_point(data = obs, aes(year, pct)) +
        geom_pointrange(data = fc, aes(2036, estimate, ymin = lo, ymax = hi, colour = scenario),
                        position = position_dodge(width = 2)) +
        facet_wrap(~ dimension, scales = "free_y") +
        labs(x = NULL, y = "% дорослих", colour = "Сценарій",
             title = "Прогноз до 2036: сценарії A–C з 95% бутстреп-інтервалами") + theme_minimal())

# ---- 3. Самотест: навчаємось на 2017, «прогнозуємо» 2022 і порівнюємо з фактом ----
d17 <- filter(d, year == 2017); d22 <- filter(d, year == 2022)
test <- bind_rows(lapply(dims, function(v) {
  r <- run(d17, v, 2022, B = 100)
  lo <- min(r$lo); hi <- max(r$hi); act <- pct(d22[[v]], d22$w)
  data.frame(dimension = v, naive_2017 = pct(d17[[v]], d17$w), system = r$estimate[r$scenario == "B"],
             range_lo = lo, range_hi = hi, actual_2022 = act,
             err_system = r$estimate[r$scenario == "B"] - act, err_naive = pct(d17[[v]], d17$w) - act,
             inside_range = act >= lo & act <= hi)
}))
print(mutate(test, across(where(is.numeric), ~ round(.x, 1))), row.names = FALSE)

